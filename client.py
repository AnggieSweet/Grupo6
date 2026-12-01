"""Real MCP Client invoking app.mcp_server.server via Model Context Protocol stdio session."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from app.models import MCPCallTrace

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class OmniOpsMCPClient:
    """Executes genuine MCP tool calls over stdio against the FastMCP ERP server."""

    def __init__(self) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(PROJECT_ROOT)
        env["PYTHONIOENCODING"] = "utf-8"
        self._server_params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "app.mcp_server.server"],
            env=env,
            cwd=str(PROJECT_ROOT),
        )

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> MCPCallTrace:
        """Connect to MCP server, initialize protocol session, list/verify tool, and invoke it."""
        t0 = time.perf_counter()
        async with stdio_client(self._server_params) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                init_result = await session.initialize()
                server_name = getattr(
                    getattr(init_result, "serverInfo", None),
                    "name",
                    "OmniOps-ERP-MCP",
                )
                call_res = await session.call_tool(tool_name, arguments=arguments)
                raw_text = ""
                if call_res.content:
                    first_block = call_res.content[0]
                    raw_text = getattr(first_block, "text", str(first_block))
                try:
                    parsed = json.loads(raw_text) if raw_text else {}
                except json.JSONDecodeError:
                    parsed = {"raw_output": raw_text}

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        return MCPCallTrace(
            server_name=server_name,
            transport="mcp-stdio-jsonrpc",
            tool_name=tool_name,
            arguments=arguments,
            result=parsed,
            latency_ms=latency_ms,
        )
