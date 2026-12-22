"""The MCP server: tools defined once, served through the official MCP SDK, as a service client."""

import anyio
import pytest
from mcp import Client

from jarvis.client import ApiError, ServiceUnavailable
from jarvis.mcp import server, tools
from jarvis.mcp.server import ServiceConnection


def test_tools_are_defined_once_with_handlers() -> None:
    names = [tool["name"] for tool in server.TOOLS_DEFINITIONS]
    assert len(names) == 40
    assert len(set(names)) == len(names)
    assert all(name.startswith("jarvis_") for name in names)
    assert names == list(tools.TOOLS)
    for spec in tools.TOOLS.values():
        assert callable(spec.handler), spec.name
        assert spec.description and spec.input_schema["type"] == "object", spec.name
    with pytest.raises(ValueError, match="defined twice"):
        tools.tool("jarvis_list_agents", "dup", {"type": "object"})(lambda client, args: None)


def test_unknown_tool_is_reported_without_starting_the_service(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(server, "CONNECTION", ServiceConnection(factory=lambda: pytest.fail("connected")))
    assert server.handle_tool_call("jarvis_does_not_exist", {}) == "Error: Unknown tool 'jarvis_does_not_exist'."


class FakeClient:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.closed = False

    def decide_approval(self, **_kwargs):
        raise self.error

    def list_agents(self):
        if self.error:
            raise self.error
        return []

    def close(self) -> None:
        self.closed = True


def test_desktop_only_approvals_are_refused_with_a_clear_message() -> None:
    client = FakeClient(ApiError(403, "Confirm this on the desktop."))
    args = {"execution_id": "e", "approval_id": "a", "decision": "APPROVED"}
    assert tools.run_tool("jarvis_submit_approval_decision", args, client) == tools.DESKTOP_ONLY


def test_api_errors_become_tool_errors() -> None:
    assert tools.run_tool("jarvis_list_agents", {}, FakeClient(ApiError(404, "Agent 'x' not found."))) == (
        "Error: Agent 'x' not found."
    )
    validation = ApiError(422, [{"msg": "Input should be a valid number"}])
    assert tools.run_tool("jarvis_list_agents", {}, FakeClient(validation)) == (
        "Error executing tool 'jarvis_list_agents': Input should be a valid number"
    )


def test_a_lost_service_is_reconnected_once() -> None:
    clients = [FakeClient(ServiceUnavailable("gone")), FakeClient()]
    made = []

    def factory():
        made.append(clients[len(made)])
        return made[-1]

    connection = ServiceConnection(factory=factory)
    assert connection.call("jarvis_list_agents", {}) == "[]"
    assert len(made) == 2 and made[0].closed

    failing = ServiceConnection(factory=lambda: FakeClient(ServiceUnavailable("still gone")))
    assert failing.call("jarvis_list_agents", {}) == "Error executing tool 'jarvis_list_agents': still gone"


def test_the_sdk_server_lists_and_calls_tools(service_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, _factory = service_client
    monkeypatch.setattr(server, "CONNECTION", ServiceConnection(factory=lambda: client))

    async def session() -> None:
        async with Client(server.build_server()) as mcp:
            listed = await mcp.list_tools()
            assert [t.name for t in listed.tools] == list(tools.TOOLS)
            assert listed.tools[0].input_schema == server.TOOLS_DEFINITIONS[0]["inputSchema"]

            result = await mcp.call_tool("jarvis_get_system_status", {})
            assert '"status": "ONLINE"' in result.content[0].text and not result.is_error

            missing = await mcp.call_tool("jarvis_get_agent", {"agent_id": "nope"})
            assert missing.content[0].text == "Error: Agent 'nope' not found." and missing.is_error

    anyio.run(session)
