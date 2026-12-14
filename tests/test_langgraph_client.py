"""Deterministic tests for the LangGraph MCP client graph without requiring Ollama."""

from __future__ import annotations

from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.types import Command
from mcp.client import Client

from enterprise_mcp_hub.client.graph import build_mcp_agent_graph
from enterprise_mcp_hub.client.mcp_bridge import load_mcp_toolkit
from enterprise_mcp_hub.config import HubSettings
from enterprise_mcp_hub.server import create_mcp_server


class ScriptedChatModel(BaseChatModel):
    """Fake async-compatible chat model replaying scripted AIMessages."""

    responses: list[AIMessage]
    _cursor: int = 0

    @property
    def _llm_type(self) -> str:
        return "scripted-mcp-fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> ScriptedChatModel:
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        if self._cursor < len(self.responses):
            msg = self.responses[self._cursor]
            self._cursor += 1
        else:
            msg = AIMessage(content="Fallback summary complete.")
        return ChatResult(generations=[ChatGeneration(message=msg)])


async def test_langgraph_read_only_flow_runs_without_interrupt() -> None:
    server = create_mcp_server(HubSettings(MOCK_MODE=True, HUB_IDEMPOTENCY_DB_PATH=":memory:"))
    llm = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_read_1",
                        "name": "hub_get_customer_360",
                        "args": {"customer_email": "sarah.chen@acme.io"},
                    }
                ],
            ),
            AIMessage(content="Acme Corp is Enterprise tier with 1 urgent open SSO ticket."),
        ]
    )

    async with Client(server) as client:
        toolkit = await load_mcp_toolkit(client)
        app = build_mcp_agent_graph(llm=llm, toolkit=toolkit, auto_approve_writes=False)
        result = await app.ainvoke(
            {"messages": [HumanMessage(content="Summarize Acme Corp")], "steps": 0},
            config={"configurable": {"thread_id": "lg-read-only"}},
        )

    assert "__interrupt__" not in result
    assert "Enterprise tier" in result["final_response"]


async def test_langgraph_hitl_approval_executes_guarded_write_over_mcp() -> None:
    server = create_mcp_server(HubSettings(MOCK_MODE=True, HUB_IDEMPOTENCY_DB_PATH=":memory:"))
    llm = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_360",
                        "name": "hub_get_customer_360",
                        "args": {"customer_email": "sarah.chen@acme.io"},
                    }
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_comment",
                        "name": "zd_add_ticket_comment",
                        "args": {
                            "ticket_id": "tkt_zd_1042",
                            "comment": "Escalated to EU Auth On-Call",
                            "public": False,
                            "idempotency_key": "lg-esc-1042-comment",
                            "confirm_write": True,
                        },
                    },
                    {
                        "id": "call_zap",
                        "name": "zapier_trigger_workflow",
                        "args": {
                            "workflow_name": "slack-escalation",
                            "payload": {"ticket_id": "tkt_zd_1042", "company": "Acme Corp"},
                            "idempotency_key": "lg-esc-1042-zap",
                            "confirm_write": True,
                        },
                    },
                ],
            ),
            AIMessage(content="Added escalation note on tkt_zd_1042 and triggered Slack alert."),
        ]
    )

    async with Client(server) as client:
        toolkit = await load_mcp_toolkit(client)
        app = build_mcp_agent_graph(llm=llm, toolkit=toolkit, auto_approve_writes=False)
        config = {"configurable": {"thread_id": "lg-hitl-approve"}}

        paused = await app.ainvoke(
            {"messages": [HumanMessage(content="Escalate Acme urgent ticket")], "steps": 0},
            config=config,
        )
        assert "__interrupt__" in paused
        pending = paused["__interrupt__"][0].value["pending_writes"]
        assert {item["tool"] for item in pending} == {
            "zd_add_ticket_comment",
            "zapier_trigger_workflow",
        }

        resumed = await app.ainvoke(Command(resume={"approved": True}), config=config)
        assert "__interrupt__" not in resumed
        assert resumed["approved_writes"] is True
        assert (
            "Escalation note" in resumed["final_response"]
            or "tkt_zd_1042" in resumed["final_response"]
        )

        # Verify downstream mock Zendesk state actually persisted via MCP read tool
        ticket_check = await client.call_tool("zd_get_ticket", {"ticket_id": "tkt_zd_1042"})
        assert ticket_check.structured_content is not None
        comments = ticket_check.structured_content["ticket"]["comments"]
        assert any("Escalated to EU Auth On-Call" in c["body"] for c in comments)


async def test_langgraph_hitl_rejection_blocks_mcp_mutation() -> None:
    server = create_mcp_server(HubSettings(MOCK_MODE=True, HUB_IDEMPOTENCY_DB_PATH=":memory:"))
    llm = ScriptedChatModel(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "id": "call_tier",
                        "name": "sf_update_customer_tier",
                        "args": {
                            "customer_id": "cust_globex_002",
                            "new_tier": "enterprise",
                            "idempotency_key": "lg-reject-01",
                            "confirm_write": True,
                        },
                    }
                ],
            ),
            AIMessage(content="Operator rejected tier upgrade; no Salesforce changes made."),
        ]
    )

    async with Client(server) as client:
        toolkit = await load_mcp_toolkit(client)
        app = build_mcp_agent_graph(llm=llm, toolkit=toolkit, auto_approve_writes=False)
        config = {"configurable": {"thread_id": "lg-hitl-reject"}}

        paused = await app.ainvoke(
            {"messages": [HumanMessage(content="Upgrade Globex to enterprise")], "steps": 0},
            config=config,
        )
        assert "__interrupt__" in paused

        resumed = await app.ainvoke(Command(resume={"approved": False}), config=config)
        assert resumed["approved_writes"] is False
        assert "rejected" in resumed["final_response"].lower()

        cust = await client.call_tool("sf_get_customer", {"query": "cust_globex_002"})
        assert cust.structured_content is not None
        assert cust.structured_content["customer"]["tier"] == "mid_market"


async def test_langgraph_bounded_steps_terminates_cleanly() -> None:
    server = create_mcp_server(HubSettings(MOCK_MODE=True, HUB_IDEMPOTENCY_DB_PATH=":memory:"))
    loop_calls = [
        AIMessage(
            content="",
            tool_calls=[
                {
                    "id": f"loop_{i}",
                    "name": "sf_get_customer",
                    "args": {"query": "Acme"},
                }
            ],
        )
        for i in range(3)
    ]
    llm = ScriptedChatModel(responses=loop_calls + [AIMessage(content="Stopped at step limit.")])

    async with Client(server) as client:
        toolkit = await load_mcp_toolkit(client)
        app = build_mcp_agent_graph(
            llm=llm,
            toolkit=toolkit,
            auto_approve_writes=True,
            max_steps=3,
        )
        result = await app.ainvoke(
            {"messages": [HumanMessage(content="Loop test")], "steps": 0},
            config={"configurable": {"thread_id": "lg-bounded"}},
        )

    assert result["steps"] == 3
    assert result["final_response"] == "Stopped at step limit."
