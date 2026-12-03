"""MCP server (stdio) for the tools in tools/registry.py. It adds no logic of its own.

Run: python -m travel_planner.mcp_server   (needs: pip install -e ".[mcp]")
stdout belongs to the protocol, so nothing else may be printed there.
"""

import asyncio
import json
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from travel_planner.tools.registry import ALL_TOOLS, export_schemas

server: Server = Server("travel-planner")
TOOLS = {tool.name: tool for tool in ALL_TOOLS}


@server.list_tools()
async def list_tools() -> list[types.Tool]:
    return [types.Tool(**schema) for schema in export_schemas()]


@server.call_tool()
async def call_tool(name: str, arguments: dict[str, Any]) -> list[types.TextContent]:
    """Run one tool; unknown tools and invalid arguments become MCP errors (isError)."""
    if name not in TOOLS:
        raise ValueError(f"Unknown tool '{name}'. Known tools: {', '.join(TOOLS)}.")
    result = await asyncio.to_thread(TOOLS[name].invoke, arguments)
    return [types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))]


async def main() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    asyncio.run(main())
