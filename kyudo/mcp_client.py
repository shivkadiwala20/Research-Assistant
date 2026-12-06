"""MCP client side: load the server's tools as LangChain tools (langchain-mcp-adapters).

`open_toolbox(settings)` opens ONE MCP session and keeps it open while a run (or the
whole API process) needs it; starting a new subprocess per tool call would be slow.

- transport "stdio" (default): the server runs as a subprocess, like in production.
- transport "memory": same MCP protocol over in-memory streams; used by tests.
"""

from __future__ import annotations

import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp.shared.memory import create_connected_server_and_client_session

from kyudo.config import PROJECT_ROOT, Settings


class Toolbox:
    """The agents' view of the MCP server: named LangChain tools."""

    def __init__(self, tools: list[BaseTool]):
        self.tools = {t.name: t for t in tools}

    def tool_info(self) -> dict[str, dict[str, Any]]:
        return {
            name: {"description": t.description, **(t.metadata or {})}
            for name, t in self.tools.items()
        }

    async def call(self, name: str, **args: Any) -> dict:
        """Call a tool and return its JSON result; raise RuntimeError on a tool error."""
        if name not in self.tools:
            raise RuntimeError(f"unknown tool {name!r}; available: {sorted(self.tools)}")
        content = await self.tools[name].ainvoke(args)
        text = _text(content)
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            # handle_tool_errors=True turns MCP errors into plain text; surface it.
            raise RuntimeError(f"{name} failed: {text}") from None


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
    return str(content)


@asynccontextmanager
async def open_toolbox(settings: Settings) -> AsyncIterator[Toolbox]:
    if settings.mcp_transport == "memory":
        from kyudo.mcp_server.server import create_server

        async with create_connected_server_and_client_session(create_server(settings)) as session:
            yield Toolbox(await load_mcp_tools(session))
        return

    client = MultiServerMCPClient(
        {
            "kyudo": {
                "transport": "stdio",
                "command": sys.executable,
                "args": ["-m", "kyudo.mcp_server.server"],
                "env": settings.mcp_env(),
                "cwd": str(PROJECT_ROOT),
            }
        }
    )
    async with client.session("kyudo") as session:
        yield Toolbox(await load_mcp_tools(session))
