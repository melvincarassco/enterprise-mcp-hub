"""Bridge between official MCP `Client` sessions and LangChain `StructuredTool`s."""

from __future__ import annotations

import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langchain_core.tools import StructuredTool, ToolException
from mcp import StdioServerParameters
from mcp.client import Client
from mcp.types import TextContent
from mcp.types import Tool as MCPTool
from pydantic import BaseModel, Field, create_model

from enterprise_mcp_hub.guardrails import GUARDED_WRITE_TOOL_NAMES, READ_TOOL_NAMES


def _json_schema_node_to_type(schema: dict[str, Any]) -> Any:
    """Map a JSON Schema property node to a Python type annotation for Pydantic."""
    if "anyOf" in schema:
        non_null = [branch for branch in schema["anyOf"] if branch.get("type") != "null"]
        if len(non_null) == 1:
            inner = _json_schema_node_to_type(non_null[0])
            return inner | None
        return Any

    json_type = schema.get("type")
    if json_type == "string":
        return str
    if json_type == "integer":
        return int
    if json_type == "number":
        return float
    if json_type == "boolean":
        return bool
    if json_type == "array":
        items = schema.get("items")
        if isinstance(items, dict):
            item_type = _json_schema_node_to_type(items)
            return list[item_type]  # type: ignore[valid-type]
        return list[Any]
    if json_type == "object":
        return dict[str, Any]
    return Any


def build_args_model(tool_name: str, input_schema: dict[str, Any]) -> type[BaseModel]:
    """Synthesize a Pydantic v2 input model from an MCP tool's JSON Schema."""
    properties: dict[str, Any] = input_schema.get("properties", {})
    required = set(input_schema.get("required", []))
    fields: dict[str, Any] = {}

    for field_name, prop_schema in properties.items():
        annotation = _json_schema_node_to_type(prop_schema)
        description = prop_schema.get("description") or prop_schema.get("title") or field_name
        if field_name in required and "default" not in prop_schema:
            fields[field_name] = (annotation, Field(..., description=description))
        else:
            default_value = prop_schema.get("default", None)
            if default_value is None and "anyOf" not in prop_schema:
                # Allow omitted optional field cleanly when schema default is non-null
                fields[field_name] = (
                    annotation,
                    Field(default=default_value, description=description),
                )
            else:
                fields[field_name] = (
                    annotation | None if default_value is None else annotation,
                    Field(default=default_value, description=description),
                )

    return create_model(f"{tool_name}_Args", **fields)


def _is_read_only_tool(tool: MCPTool) -> bool:
    """Determine read-only vs. guarded-write classification from MCP annotations."""
    if tool.annotations and tool.annotations.read_only_hint is not None:
        return bool(tool.annotations.read_only_hint)
    if tool.name in READ_TOOL_NAMES:
        return True
    if tool.name in GUARDED_WRITE_TOOL_NAMES:
        return False
    return False


@dataclass(frozen=True)
class MCPToolkit:
    """Discovered MCP tools partitioned into safe read tools and guarded write tools."""

    all_tools: list[StructuredTool]
    read_tools: list[StructuredTool]
    write_tools: list[StructuredTool]
    read_tool_names: frozenset[str]
    write_tool_names: frozenset[str]


async def load_mcp_toolkit(client: Client) -> MCPToolkit:
    """Discover tools over an active MCP Client session and wrap them for LangGraph."""
    listed = await client.list_tools()
    all_tools: list[StructuredTool] = []
    read_tools: list[StructuredTool] = []
    write_tools: list[StructuredTool] = []
    read_names: set[str] = set()
    write_names: set[str] = set()

    for mcp_tool in listed.tools:
        args_model = build_args_model(mcp_tool.name, mcp_tool.input_schema)
        is_read_only = _is_read_only_tool(mcp_tool)

        async def _call_mcp_tool(
            _tool_name: str = mcp_tool.name,
            **kwargs: Any,
        ) -> str:
            cleaned = {k: v for k, v in kwargs.items() if v is not None}
            result = await client.call_tool(_tool_name, cleaned)
            if result.structured_content is not None:
                rendered = json.dumps(result.structured_content, indent=2)
            else:
                text_parts = [
                    block.text for block in result.content if isinstance(block, TextContent)
                ]
                rendered = "\n".join(text_parts) if text_parts else "{}"

            if result.is_error:
                raise ToolException(rendered)
            return rendered

        lc_tool = StructuredTool.from_function(
            coroutine=_call_mcp_tool,
            name=mcp_tool.name,
            description=mcp_tool.description or mcp_tool.name,
            args_schema=args_model,
        )
        all_tools.append(lc_tool)
        if is_read_only:
            read_tools.append(lc_tool)
            read_names.add(mcp_tool.name)
        else:
            write_tools.append(lc_tool)
            write_names.add(mcp_tool.name)

    return MCPToolkit(
        all_tools=all_tools,
        read_tools=read_tools,
        write_tools=write_tools,
        read_tool_names=frozenset(read_names),
        write_tool_names=frozenset(write_names),
    )


@asynccontextmanager
async def connect_stdio_mcp_client(
    *,
    env: dict[str, str] | None = None,
) -> AsyncIterator[Client]:
    """Spawn `python -m enterprise_mcp_hub.server` over standard MCP stdio transport."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "enterprise_mcp_hub.server"],
        env=env,
    )
    async with Client(params) as client:
        yield client
