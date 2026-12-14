"""LangGraph agent graph consuming Enterprise MCP Hub tools with read/write separation."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt
from typing_extensions import TypedDict

from enterprise_mcp_hub.client.mcp_bridge import MCPToolkit

DEFAULT_MAX_STEPS = 8

HUB_AGENT_SYSTEM_PROMPT = (
    "You are an Enterprise Operations Copilot connected to Zendesk, Salesforce, and Zapier "
    "via the Enterprise MCP Hub.\n"
    "Rules:\n"
    "1) Always gather context with read-only tools first (such as hub_get_customer_360, "
    "sf_get_customer, zd_list_tickets, zd_get_ticket).\n"
    "2) Guarded write tools (zd_create_ticket, zd_add_ticket_comment, "
    "sf_update_customer_tier, zapier_trigger_workflow) require a unique deterministic "
    "idempotency_key (e.g. 'esc-acme-1042-v1').\n"
    "3) Use confirm_write=False when previewing/dry-running a mutation, and confirm_write=True "
    "only when the user explicitly requests execution.\n"
    "4) After completing required tool calls, summarize the exact evidence and outcomes concisely."
)


class HubAgentState(TypedDict, total=False):
    """Explicit state tracked across LangGraph nodes."""

    messages: Annotated[list[AnyMessage], add_messages]
    steps: int
    approved_writes: bool | None
    final_response: str


def build_mcp_agent_graph(
    *,
    llm: BaseChatModel,
    toolkit: MCPToolkit,
    auto_approve_writes: bool = False,
    max_steps: int = DEFAULT_MAX_STEPS,
    checkpointer: Any | None = None,
) -> Any:
    """Compile a LangGraph StateGraph separating read-only vs. guarded write MCP tools."""
    llm_with_tools = llm.bind_tools(toolkit.all_tools)
    read_tool_node = ToolNode(toolkit.read_tools, handle_tool_errors=True)
    # Use all_tools on the approved write branch in case a turn batches read + write calls.
    write_tool_node = ToolNode(toolkit.all_tools, handle_tool_errors=True)

    async def agent_node(state: HubAgentState) -> dict[str, Any]:
        messages = [SystemMessage(content=HUB_AGENT_SYSTEM_PROMPT), *state.get("messages", [])]
        response = await llm_with_tools.ainvoke(messages)
        next_steps = state.get("steps", 0) + 1
        content = response.content if isinstance(response, AIMessage) else str(response)
        update: dict[str, Any] = {
            "messages": [response],
            "steps": next_steps,
        }
        if not getattr(response, "tool_calls", None):
            update["final_response"] = str(content)
        return update

    def write_approval_gate(
        state: HubAgentState,
    ) -> Command[Literal["guarded_write_tools", "agent"]]:
        last_message = state["messages"][-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []
        pending_writes = [
            {"id": tc["id"], "tool": tc["name"], "args": tc["args"]}
            for tc in tool_calls
            if tc["name"] in toolkit.write_tool_names
        ]

        if auto_approve_writes:
            return Command(
                update={"approved_writes": True},
                goto="guarded_write_tools",
            )

        decision = interrupt(
            {
                "question": "Approve guarded MCP write tool execution?",
                "pending_writes": pending_writes,
            }
        )
        approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)

        if approved:
            return Command(
                update={"approved_writes": True},
                goto="guarded_write_tools",
            )

        denials = [
            ToolMessage(
                tool_call_id=tc["id"],
                content=(
                    f"DENIED by operator: guarded write tool {tc['name']}({tc['args']}) "
                    "was rejected. Do not retry this mutation; summarize findings clearly."
                ),
            )
            for tc in tool_calls
        ]
        return Command(
            update={"approved_writes": False, "messages": denials},
            goto="agent",
        )

    async def finalize_max_steps_node(state: HubAgentState) -> dict[str, Any]:
        history = list(state.get("messages", []))
        if history and isinstance(history[-1], AIMessage) and history[-1].tool_calls:
            for tc in history[-1].tool_calls:
                history.append(
                    ToolMessage(
                        tool_call_id=tc["id"],
                        content="Step budget reached; summarize available MCP observations.",
                    )
                )
        response = await llm.ainvoke(
            [
                SystemMessage(
                    content=(
                        "Step limit reached. Provide a concise summary of all retrieved "
                        "customer/ticket context and pending actions."
                    )
                ),
                *history,
            ]
        )
        content = response.content if isinstance(response, AIMessage) else str(response)
        return {
            "messages": [response],
            "final_response": str(content),
        }

    def route_after_agent(
        state: HubAgentState,
    ) -> Literal["read_tools", "write_approval_gate", "finalize_max_steps", "__end__"]:
        last_message = state["messages"][-1]
        tool_calls = getattr(last_message, "tool_calls", None) or []

        if not tool_calls:
            return "__end__"

        if state.get("steps", 0) >= max_steps:
            return "finalize_max_steps"

        if any(tc["name"] in toolkit.write_tool_names for tc in tool_calls):
            return "write_approval_gate"

        return "read_tools"

    graph = StateGraph(HubAgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("read_tools", read_tool_node)
    graph.add_node("write_approval_gate", write_approval_gate)
    graph.add_node("guarded_write_tools", write_tool_node)
    graph.add_node("finalize_max_steps", finalize_max_steps_node)

    graph.add_edge(START, "agent")
    graph.add_conditional_edges(
        "agent",
        route_after_agent,
        {
            "read_tools": "read_tools",
            "write_approval_gate": "write_approval_gate",
            "finalize_max_steps": "finalize_max_steps",
            "__end__": END,
        },
    )
    graph.add_edge("read_tools", "agent")
    graph.add_edge("guarded_write_tools", "agent")
    graph.add_edge("finalize_max_steps", END)

    resolved_checkpointer = checkpointer if checkpointer is not None else MemorySaver()
    return graph.compile(checkpointer=resolved_checkpointer)
