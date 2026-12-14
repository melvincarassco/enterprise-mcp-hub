"""End-to-end tests for the standard MCP Server over in-process & stdio transports."""

from __future__ import annotations

import json

from mcp.client import Client
from mcp.types import TextResourceContents

from enterprise_mcp_hub.client.mcp_bridge import connect_stdio_mcp_client
from enterprise_mcp_hub.config import HubSettings
from enterprise_mcp_hub.guardrails import GUARDED_WRITE_TOOL_NAMES, READ_TOOL_NAMES
from enterprise_mcp_hub.server import create_mcp_server


async def test_mcp_server_tool_annotations_and_resources() -> None:
    server = create_mcp_server(HubSettings(MOCK_MODE=True, HUB_IDEMPOTENCY_DB_PATH=":memory:"))
    async with Client(server) as client:
        listed = await client.list_tools()
        by_name = {tool.name: tool for tool in listed.tools}

        assert set(by_name.keys()) == READ_TOOL_NAMES | GUARDED_WRITE_TOOL_NAMES
        for name in READ_TOOL_NAMES:
            assert by_name[name].annotations is not None
            assert by_name[name].annotations.read_only_hint is True
        for name in GUARDED_WRITE_TOOL_NAMES:
            assert by_name[name].annotations is not None
            assert by_name[name].annotations.read_only_hint is False
            assert by_name[name].annotations.idempotent_hint is True

        resources = await client.list_resources()
        uris = {str(r.uri) for r in resources.resources}
        assert {"hub://schemas/canonical", "hub://status"} <= uris

        status_res = await client.read_resource("hub://status")
        first = status_res.contents[0]
        assert isinstance(first, TextResourceContents)
        status_json = json.loads(first.text)
        assert status_json["mode"] == "mock"

        schema_res = await client.read_resource("hub://schemas/canonical")
        schema_first = schema_res.contents[0]
        assert isinstance(schema_first, TextResourceContents)
        schema_json = json.loads(schema_first.text)
        assert {"CustomerRecord", "SupportTicket", "Customer360View", "WriteActionResult"} <= set(
            schema_json.keys()
        )


async def test_mcp_read_and_guarded_write_lifecycle() -> None:
    server = create_mcp_server(HubSettings(MOCK_MODE=True, HUB_IDEMPOTENCY_DB_PATH=":memory:"))
    async with Client(server) as client:
        view_res = await client.call_tool(
            "hub_get_customer_360",
            {"customer_email": "sarah.chen@acme.io"},
        )
        assert view_res.is_error is False
        view = view_res.structured_content
        assert view is not None
        assert view["customer"]["company"] == "Acme Corp"
        assert view["urgent_ticket_count"] == 1
        assert view["escalation_recommended"] is True

        # 1) Dry-run create ticket (confirm_write=False)
        dry_res = await client.call_tool(
            "zd_create_ticket",
            {
                "requester_email": "sarah.chen@acme.io",
                "subject": "Follow-up RCA",
                "description": "Track EU SAML fix",
                "priority": "high",
                "idempotency_key": "mcp-create-001",
                "confirm_write": False,
            },
        )
        assert dry_res.is_error is False
        assert dry_res.structured_content is not None
        assert dry_res.structured_content["status"] == "dry_run"

        # Verify dry-run created zero tickets
        list_before = await client.call_tool(
            "zd_list_tickets", {"customer_email": "sarah.chen@acme.io"}
        )
        assert list_before.structured_content is not None
        assert list_before.structured_content["count"] == 2

        # 2) Execute confirmed write with same key
        exec_res = await client.call_tool(
            "zd_create_ticket",
            {
                "requester_email": "sarah.chen@acme.io",
                "subject": "Follow-up RCA",
                "description": "Track EU SAML fix",
                "priority": "high",
                "idempotency_key": "mcp-create-001",
                "confirm_write": True,
            },
        )
        assert exec_res.is_error is False
        assert exec_res.structured_content is not None
        assert exec_res.structured_content["status"] == "executed"
        created_id = exec_res.structured_content["resource_id"]

        # 3) Idempotent replay returns cached ticket without creating duplicate
        replay_res = await client.call_tool(
            "zd_create_ticket",
            {
                "requester_email": "sarah.chen@acme.io",
                "subject": "Follow-up RCA",
                "description": "Track EU SAML fix",
                "priority": "high",
                "idempotency_key": "mcp-create-001",
                "confirm_write": True,
            },
        )
        assert replay_res.structured_content is not None
        assert replay_res.structured_content["status"] == "replayed"
        assert replay_res.structured_content["replayed"] is True
        assert replay_res.structured_content["resource_id"] == created_id

        list_after = await client.call_tool(
            "zd_list_tickets", {"customer_email": "sarah.chen@acme.io"}
        )
        assert list_after.structured_content is not None
        assert list_after.structured_content["count"] == 3

        # 4) Key reuse with changed payload triggers structured MCP ToolError
        conflict_res = await client.call_tool(
            "zd_create_ticket",
            {
                "requester_email": "sarah.chen@acme.io",
                "subject": "Different subject!",
                "description": "Track EU SAML fix",
                "priority": "high",
                "idempotency_key": "mcp-create-001",
                "confirm_write": True,
            },
        )
        assert conflict_res.is_error is True

        # 5) Remaining guarded write tools + audit log over MCP
        comment_res = await client.call_tool(
            "zd_add_ticket_comment",
            {
                "ticket_id": "tkt_zd_1042",
                "comment": "Rotating EU IdP cert",
                "public": False,
                "new_status": "pending",
                "idempotency_key": "mcp-comment-1042",
                "confirm_write": True,
            },
        )
        assert comment_res.is_error is False
        assert comment_res.structured_content is not None
        assert comment_res.structured_content["status"] == "executed"

        tier_res = await client.call_tool(
            "sf_update_customer_tier",
            {
                "customer_id": "cust_globex_002",
                "new_tier": "enterprise",
                "account_status": "active",
                "idempotency_key": "mcp-sf-upgrade-1",
                "confirm_write": True,
            },
        )
        assert tier_res.is_error is False
        assert tier_res.structured_content is not None
        assert tier_res.structured_content["data"]["customer"]["tier"] == "enterprise"

        zap_res = await client.call_tool(
            "zapier_trigger_workflow",
            {
                "workflow_name": "pagerduty-page",
                "payload": {"ticket": "tkt_zd_1042"},
                "idempotency_key": "mcp-zap-1",
                "confirm_write": True,
            },
        )
        assert zap_res.is_error is False
        assert zap_res.structured_content is not None
        assert zap_res.structured_content["status"] == "executed"

        audit_res = await client.call_tool("hub_get_audit_log", {"limit": 10})
        assert audit_res.is_error is False
        assert audit_res.structured_content is not None
        assert audit_res.structured_content["count"] >= 5


async def test_real_stdio_mcp_transport_smoke() -> None:
    async with connect_stdio_mcp_client(
        env={"MOCK_MODE": "true", "HUB_ALLOW_WRITES": "true"}
    ) as client:
        res = await client.call_tool("sf_get_customer", {"query": "Globex"})
        assert res.is_error is False
        assert res.structured_content is not None
        assert res.structured_content["found"] is True
        assert res.structured_content["customer"]["company"] == "Globex Inc"
