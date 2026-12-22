"""Connectors over REST, the client, MCP and the CLI: same path, same rules."""

from __future__ import annotations

import argparse
import json

import pytest

from jarvis import cli
from jarvis.cli import admin
from jarvis.client import ApiError
from jarvis.engine.connectors import registry
from jarvis.engine.connectors.mock import MockConnector
from jarvis.engine.policy.confirm import CONFIRM_TOKENS
from jarvis.kernel import db as kernel_db
from jarvis.kernel.events import ResultItem
from jarvis.mcp import server
from jarvis.mcp.server import ServiceConnection, handle_tool_call

MARKER = "ZEBRA-7731"
SEND = {"to": "Priya", "body": MARKER}


@pytest.fixture
def client(service_client, monkeypatch):
    client, factory = service_client
    monkeypatch.setattr(MockConnector, "done", [])
    monkeypatch.setattr(MockConnector, "letters", [ResultItem(title="From Priya", detail=MARKER)])
    monkeypatch.setattr(server, "CONNECTION", ServiceConnection(factory=lambda: client))
    monkeypatch.setattr("jarvis.engine.facade.SessionLocal", factory)
    monkeypatch.setattr(kernel_db, "SessionLocal", factory)
    with registry.registered(MockConnector):
        yield client


def test_list_run_and_activity(client) -> None:
    [info] = [c for c in client.connectors() if c.id == "mock"]
    assert info.state == "connected" and info.hosts == ["api.example.com"] and not info.needs_sign_in
    assert {a.name: a.effect for a in info.actions}["mock_send"] == "message"
    shown = client.run_connector("mock_list", source="desktop")
    assert shown.status == "done" and shown.items[0].detail == MARKER
    assert client.connector_activity("mock", limit=1)[0].summary == "List letters: done"
    assert client.disconnect("mock").id == "mock"
    for call in (lambda: client.run_connector("mock_teleport"), lambda: client.connector_activity("nope")):
        with pytest.raises(ApiError) as missing:
            call()
        assert missing.value.status_code == 404
    with pytest.raises(ApiError) as refused:
        client.connect("mock")
    assert refused.value.status_code == 400 and "no sign-in" in str(refused.value.detail)


def test_a_waiting_action_carries_its_preview_and_expiry(client) -> None:
    waiting = client.run_connector("mock_send", SEND)
    [approval] = client.pending_approvals()
    assert approval.id == waiting.approval_id and approval.expires_at.tzinfo is not None
    assert approval.preview["fields"] == [{"label": "To", "value": "priya@example.com"}]
    with pytest.raises(ApiError) as refused:
        client.decide_approval(waiting.execution_id, waiting.approval_id, "APPROVED")
    assert refused.value.status_code == 403 and MockConnector.done == []


def test_mcp_gets_neither_private_results_nor_what_will_be_sent(client) -> None:
    listed = json.loads(handle_tool_call("jarvis_list_connectors", {}))
    [info] = [c for c in listed if c["id"] == "mock"]
    assert {a["name"]: a["needs_confirmation"] for a in info["actions"]}["mock_buy"] is True
    answers = [
        handle_tool_call("jarvis_run_connector_action", {"name": "mock_list"}),
        handle_tool_call("jarvis_run_connector_action", {"name": "mock_send", "args": SEND}),
        handle_tool_call("jarvis_list_pending_approvals", {}),
        handle_tool_call("jarvis_list_executions", {}),
        handle_tool_call("jarvis_query_audit_logs", {}),
    ]
    assert json.loads(answers[1])["status"] == "waiting"
    assert not [a for a in answers if MARKER in a or "priya@example.com" in a]
    done = json.loads(handle_tool_call("jarvis_run_connector_action", {"name": "mock_note", "args": {"text": "x"}}))
    assert done["status"] == "done" and MockConnector.done == [("note", {"text": "x"})]


def test_the_cli_lists_runs_and_waits(client, capsys) -> None:
    def run(*argv: str) -> tuple[int, str]:
        code = cli._connectors(cli._parser().parse_args(["connectors", *argv]), client)
        return code, capsys.readouterr().out

    assert "mock_send (confirmed on the desktop)" in run()[1]
    assert run("run", "mock_note", "text=a=b") == (0, "Done, sir.\n") or MockConnector.done[-1][1] == {"text": "a=b"}
    assert run("run", "mock_buy", "item=Tea", "price_inr=90")[0] == 0 and MockConnector.done[-1][0] == "note"
    assert run("run", "mock_note", "text")[0] == 2
    assert run("run", "mock_teleport")[0] == 1
    assert isinstance(cli._parser().parse_args(["connectors"]), argparse.Namespace)


def test_the_admin_command_cannot_approve_what_only_the_desktop_may(client, capsys) -> None:
    waiting = client.run_connector("mock_send", SEND)
    admin.main(["approve", waiting.approval_id])
    assert "confirm it on the Jarvis desktop" in capsys.readouterr().out
    assert MockConnector.done == [] and client.pending_approvals()
    admin.main(["reject", waiting.approval_id])
    assert "Successfully resolved" in capsys.readouterr().out and not client.pending_approvals()
    CONFIRM_TOKENS.clear()
