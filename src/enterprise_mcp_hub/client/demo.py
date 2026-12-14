"""Interactive LangGraph + Ollama (qwen3) demo connected over standard MCP stdio."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from typing import Any

from langchain_core.messages import HumanMessage
from langchain_ollama import ChatOllama
from langgraph.types import Command

from enterprise_mcp_hub.client.graph import build_mcp_agent_graph
from enterprise_mcp_hub.client.mcp_bridge import connect_stdio_mcp_client, load_mcp_toolkit
from enterprise_mcp_hub.config import HubSettings

DEFAULT_PROMPT = (
    "Look up Acme Corp's Customer 360 view for sarah.chen@acme.io. "
    "If there is an urgent open ticket, add an internal escalation note to that ticket "
    "and trigger the 'slack-escalation' Zapier workflow using idempotency keys and "
    "confirm_write=True."
)


async def run_demo(
    *,
    prompt: str,
    model: str,
    base_url: str,
    auto_approve: bool,
) -> None:
    """Spawn the MCP server via stdio, discover tools, and run the LangGraph agent."""
    child_env = dict(os.environ)
    child_env.setdefault("MOCK_MODE", "true")
    child_env.setdefault("HUB_ALLOW_WRITES", "true")

    print(
        "[MCP Client] Connecting via stdio -> `python -m enterprise_mcp_hub.server` "
        f"(MOCK_MODE={child_env['MOCK_MODE']})"
    )
    async with connect_stdio_mcp_client(env=child_env) as mcp_client:
        toolkit = await load_mcp_toolkit(mcp_client)
        print(f"[MCP Client] Discovered {len(toolkit.all_tools)} tools:")
        print(f"  - Read-only ({len(toolkit.read_tools)}): {sorted(toolkit.read_tool_names)}")
        print(
            f"  - Guarded writes ({len(toolkit.write_tools)}): "
            f"{sorted(toolkit.write_tool_names)}"
        )

        llm = ChatOllama(model=model, base_url=base_url, temperature=0)
        app = build_mcp_agent_graph(
            llm=llm,
            toolkit=toolkit,
            auto_approve_writes=auto_approve,
        )

        config: dict[str, Any] = {"configurable": {"thread_id": "enterprise-mcp-demo"}}
        print(f"\n[Ollama {model}] Prompt: {prompt}\n")

        result = await app.ainvoke(
            {"messages": [HumanMessage(content=prompt)], "steps": 0},
            config=config,
        )

        while "__interrupt__" in result:
            payload = result["__interrupt__"][0].value
            print("\n[HITL Guardrail] Pending guarded write action(s):")
            for item in payload.get("pending_writes", []):
                print(f"  * {item['tool']}({item['args']})")
            answer = input("Approve guarded write execution? [y/N]: ").strip().lower()
            approved = answer in {"y", "yes"}
            result = await app.ainvoke(Command(resume={"approved": approved}), config=config)

        print("\n=== Final Agent Response ===")
        print(result.get("final_response") or result["messages"][-1].content)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI options for the LangGraph MCP client demo."""
    settings = HubSettings()
    parser = argparse.ArgumentParser(
        description="Run the LangGraph MCP Client demo with local Ollama (qwen3)."
    )
    parser.add_argument("--prompt", default=DEFAULT_PROMPT, help="User request to execute")
    parser.add_argument("--model", default=settings.ollama_model, help="Ollama model name")
    parser.add_argument("--base-url", default=settings.ollama_base_url, help="Ollama server URL")
    parser.add_argument(
        "--auto-approve",
        action="store_true",
        help="Skip interactive HITL prompt and auto-approve guarded write calls.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    """CLI entrypoint for `enterprise-mcp-demo`."""
    args = parse_args(argv)
    try:
        asyncio.run(
            run_demo(
                prompt=args.prompt,
                model=args.model,
                base_url=args.base_url,
                auto_approve=args.auto_approve,
            )
        )
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)


if __name__ == "__main__":
    main()
