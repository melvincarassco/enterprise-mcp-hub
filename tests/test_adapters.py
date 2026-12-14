"""Tests for MOCK_MODE=true local adapters and HTTP adapter stubs via respx."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from enterprise_mcp_hub.adapters import (
    AdapterBundle,
    AdapterError,
    HttpSalesforceAdapter,
    HttpZapierAdapter,
    HttpZendeskAdapter,
    ResourceNotFoundError,
    build_adapter_bundle,
)
from enterprise_mcp_hub.config import ConfigurationError, HubSettings


async def test_mock_adapters_crud_and_statefulness(mock_adapters: AdapterBundle) -> None:
    assert mock_adapters.mode == "mock"

    customer = await mock_adapters.salesforce.get_customer("sarah.chen@acme.io")
    assert customer is not None
    assert customer.company == "Acme Corp"
    assert customer.tier == "enterprise"

    updated = await mock_adapters.salesforce.update_customer_tier(
        customer.canonical_id,
        account_status="at_risk",
        note="Escalated due to EU SSO outage",
    )
    assert updated.account_status == "at_risk"
    assert any(t.startswith("note:") for t in updated.tags)

    tickets = await mock_adapters.zendesk.list_tickets(customer_email="sarah.chen@acme.io")
    assert len(tickets) == 2

    created = await mock_adapters.zendesk.create_ticket(
        requester_email="sarah.chen@acme.io",
        subject="Follow-up postmortem review",
        description="Schedule RCA call with Acme SREs",
        priority="high",
    )
    assert created.status == "new"

    commented = await mock_adapters.zendesk.add_comment(
        created.canonical_id,
        comment="Internal prep note",
        public=False,
        new_status="pending",
    )
    assert commented.status == "pending"
    assert len(commented.comments) == 1

    dispatch = await mock_adapters.zapier.trigger_workflow(
        workflow_name="slack-escalation",
        payload={"ticket_id": created.canonical_id},
        idempotency_key="zap-1",
    )
    assert dispatch.status == "accepted"
    assert dispatch.workflow_name == "slack-escalation"


async def test_mock_adapters_raise_not_found(mock_adapters: AdapterBundle) -> None:
    with pytest.raises(ResourceNotFoundError):
        await mock_adapters.salesforce.update_customer_tier("cust_missing", new_tier="enterprise")

    with pytest.raises(ResourceNotFoundError):
        await mock_adapters.zendesk.add_comment("tkt_missing", comment="hi")


def test_http_mode_requires_credentials() -> None:
    settings = HubSettings(MOCK_MODE=False)
    with pytest.raises(ConfigurationError, match="SALESFORCE_INSTANCE_URL"):
        build_adapter_bundle(settings)


@respx.mock
async def test_http_salesforce_adapter_stub() -> None:
    base = "https://acme.my.salesforce.com/services/data/v61.0"
    respx.get(f"{base}/query").mock(
        return_value=httpx.Response(
            200,
            json={
                "records": [
                    {
                        "Id": "001SF999",
                        "Name": "Stark Industries",
                        "Primary_Contact_Name__c": "Pepper Potts",
                        "Primary_Contact_Email__c": "pepper@stark.io",
                        "Tier__c": "Enterprise",
                        "Account_Status__c": "Active",
                        "AnnualRevenue": 400000,
                    }
                ]
            },
        )
    )
    patch_route = respx.patch(f"{base}/sobjects/Account/001SF999").mock(
        return_value=httpx.Response(204)
    )

    async with httpx.AsyncClient() as client:
        adapter = HttpSalesforceAdapter(
            instance_url="https://acme.my.salesforce.com",
            access_token="sf-token",
            http_client=client,
        )
        cust = await adapter.get_customer("pepper@stark.io")
        assert cust is not None
        assert cust.company == "Stark Industries"

        updated = await adapter.update_customer_tier("001SF999", account_status="at_risk")
        assert updated.external_ids["salesforce"] == "001SF999"
        assert patch_route.called


@respx.mock
async def test_http_zendesk_adapter_stub_and_idempotency_header() -> None:
    base = "https://acme.zendesk.com/api/v2"
    respx.get(f"{base}/search.json").mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": 77,
                        "subject": "Webhook timeout",
                        "description": "Timeouts on eu-west",
                        "status": "open",
                        "priority": "urgent",
                    }
                ]
            },
        )
    )
    create_route = respx.post(f"{base}/tickets.json").mock(
        return_value=httpx.Response(
            201,
            json={
                "ticket": {
                    "id": 88,
                    "subject": "New HTTP ticket",
                    "description": "Created via stub",
                    "status": "new",
                    "priority": "high",
                }
            },
        )
    )

    async with httpx.AsyncClient() as client:
        adapter = HttpZendeskAdapter(
            subdomain="acme",
            email="ops@acme.io",
            api_token="zd-secret",
            http_client=client,
        )
        tickets = await adapter.list_tickets(customer_email="sarah@acme.io", status="open")
        assert len(tickets) == 1
        assert tickets[0].canonical_id == "tkt_zd_77"

        created = await adapter.create_ticket(
            requester_email="sarah@acme.io",
            subject="New HTTP ticket",
            description="Created via stub",
            priority="high",
            idempotency_key="zd-key-88",
        )
        assert created.canonical_id == "tkt_zd_88"
        sent_headers = create_route.calls.last.request.headers
        assert sent_headers["Idempotency-Key"] == "zd-key-88"


@respx.mock
async def test_http_zapier_adapter_stub_and_error_handling() -> None:
    hook_url = "https://hooks.zapier.com/hooks/catch/123/abc"
    route = respx.post(hook_url).mock(
        return_value=httpx.Response(200, json={"status": "success", "id": "zap-live-42"})
    )

    async with httpx.AsyncClient() as client:
        adapter = HttpZapierAdapter(webhook_url=hook_url, http_client=client)
        receipt = await adapter.trigger_workflow(
            workflow_name="slack-escalation",
            payload={"account": "Acme"},
            idempotency_key="zap-key-1",
        )
        assert receipt.dispatch_id == "zap-live-42"
        sent = json.loads(route.calls.last.request.content)
        assert sent["workflow_name"] == "slack-escalation"
        assert route.calls.last.request.headers["X-Idempotency-Key"] == "zap-key-1"

    respx.post(hook_url).mock(return_value=httpx.Response(502, text="Bad Gateway"))
    async with httpx.AsyncClient() as client:
        adapter = HttpZapierAdapter(webhook_url=hook_url, http_client=client)
        with pytest.raises(AdapterError, match="502"):
            await adapter.trigger_workflow(
                workflow_name="slack-escalation",
                payload={},
                idempotency_key="zap-key-2",
            )
