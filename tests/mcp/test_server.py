"""The MCP server module loads and still exposes its full tool set."""

from jarvis.mcp import server


def test_tool_definitions() -> None:
    names = [tool["name"] for tool in server.TOOLS_DEFINITIONS]
    assert len(names) == 38
    assert len(set(names)) == len(names)
    assert all(name.startswith("jarvis_") for name in names)


def test_unknown_tool_is_reported() -> None:
    result = server.handle_tool_call("jarvis_does_not_exist", {})
    assert "unknown" in result.lower() or "error" in result.lower()
