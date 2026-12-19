"""The MCP server for Claude Desktop: the official MCP SDK over stdio, as a client of the service.

`jarvis mcp` (or the root `mcp_server.py` shim) runs this. The tools in `jarvis.mcp.tools`
call the Jarvis service through `jarvis.client`; the first call starts the service in the
background if it isn't running (`ensure_service`). Nothing here touches the database.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from typing import Any

import anyio
import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.stdio import stdio_server

from jarvis.client import JarvisClient, ServiceUnavailable, ensure_service
from jarvis.mcp.tools import TOOLS, run_tool

SERVER_NAME = "jarvis-mcp-server"
SERVER_VERSION = "2.0.0"

#: The tools as MCP lists them (name, description, inputSchema).
TOOLS_DEFINITIONS: list[dict[str, Any]] = [spec.definition() for spec in TOOLS.values()]

log = logging.getLogger("jarvis.mcp")


class ServiceConnection:
    """One service client per process, opened on first use.

    If the service has gone away, the next call reconnects once (starting it again);
    a second failure is reported as the tool's error text.
    """

    def __init__(self, factory: Callable[[], JarvisClient] | None = None) -> None:
        self._factory = factory or self._connect
        self._client: JarvisClient | None = None
        self._lock = threading.Lock()

    @staticmethod
    def _connect() -> JarvisClient:
        return JarvisClient(ensure_service())

    def _get(self) -> JarvisClient:
        with self._lock:
            if self._client is None:
                self._client = self._factory()
            return self._client

    def reset(self) -> None:
        with self._lock:
            client, self._client = self._client, None
        if client is not None:
            client.close()

    def call(self, name: str, arguments: dict[str, Any]) -> str:
        if name not in TOOLS:
            return f"Error: Unknown tool '{name}'."
        for attempt in (1, 2):
            try:
                return run_tool(name, arguments, self._get())
            except ServiceUnavailable as exc:
                self.reset()
                if attempt == 2:
                    return f"Error executing tool '{name}': {exc}"
                log.warning("Jarvis service unavailable (%s); reconnecting.", exc)
        raise AssertionError("unreachable")


CONNECTION = ServiceConnection()


def handle_tool_call(tool_name: str, arguments: dict[str, Any]) -> str:
    """Run one MCP tool against the Jarvis service and return its text result."""
    return CONNECTION.call(tool_name, arguments or {})


async def _list_tools(_ctx: Any, _params: Any) -> types.ListToolsResult:
    return types.ListToolsResult(
        tools=[
            types.Tool(name=spec.name, description=spec.description, input_schema=spec.input_schema)
            for spec in TOOLS.values()
        ]
    )


async def _call_tool(_ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
    # Tools make blocking HTTP calls (and may start the service), so keep them off the event loop.
    text = await anyio.to_thread.run_sync(handle_tool_call, params.name, dict(params.arguments or {}))
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=text)],
        is_error=text.startswith("Error"),
    )


def build_server() -> Server:
    return Server(SERVER_NAME, version=SERVER_VERSION, on_list_tools=_list_tools, on_call_tool=_call_tool)


async def _serve() -> None:
    server = build_server()
    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream, server.create_initialization_options())


def main() -> None:
    # stdout carries the protocol; everything else goes to stderr.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    try:
        anyio.run(_serve)
    finally:
        CONNECTION.reset()


if __name__ == "__main__":
    main()
