"""The MCP server, started as a real subprocess and used through the MCP client over stdio."""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("mcp")  # optional dependency: pip install -e ".[mcp]"

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from travel_planner.tools.registry import ALL_TOOLS  # noqa: E402


def test_mcp_server_lists_and_runs_the_registry_tools(tool_env: Path) -> None:
    async def use_server() -> tuple[list[str], Any, Any]:
        parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "travel_planner.mcp_server"],
            env=dict(os.environ),
            cwd=tool_env,
        )
        async with stdio_client(parameters) as streams, ClientSession(*streams) as session:
            await session.initialize()
            names = [tool.name for tool in (await session.list_tools()).tools]
            query = {"city": "Baku", "category": "hotel"}
            found = await session.call_tool("search_places", query)
            invalid = await session.call_tool("search_places", {"city": "Baku"})
            return names, found, invalid

    names, found, invalid = asyncio.run(asyncio.wait_for(use_server(), timeout=60))

    assert names == [tool.name for tool in ALL_TOOLS]
    assert len(json.loads(found.content[0].text)["places"]) == 4 and not found.isError
    assert invalid.isError  # the category is missing
    assert '"search_places"' in (tool_env / "logs" / "agent.jsonl").read_text(encoding="utf-8")
