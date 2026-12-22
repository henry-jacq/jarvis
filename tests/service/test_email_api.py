"""Email through the service: Claude Desktop (MCP) can ask for a send, but never sees any mail."""

from __future__ import annotations

import json

import pytest

from jarvis.engine.connectors.service import RECENT
from jarvis.kernel import db as kernel_db
from jarvis.mcp import server
from jarvis.mcp.server import ServiceConnection, handle_tool_call
from tests.engine.connectors import fake_gmail

MARKER = "ZEBRA-7731"


@pytest.fixture
def client(service_client, monkeypatch):
    client, factory = service_client
    monkeypatch.setattr(server, "CONNECTION", ServiceConnection(factory=lambda: client))
    monkeypatch.setattr("jarvis.engine.facade.SessionLocal", factory)
    monkeypatch.setattr(kernel_db, "SessionLocal", factory)
    RECENT.forget()
    yield client


def test_mcp_never_gets_mail(client, monkeypatch) -> None:
    gmail = fake_gmail.install(monkeypatch)
    gmail.add("m1", f"{MARKER} <{MARKER}@example.com>", MARKER, MARKER, snippet=MARKER)
    gmail.add("m2", f"{MARKER} <{MARKER}.two@example.com>", MARKER, MARKER)
    assert client.run_connector("email_list", source="desktop").items[0].subtitle == MARKER

    def run(name: str, **args: object) -> str:
        return handle_tool_call("jarvis_run_connector_action", {"name": name, "args": args})

    refused = [run("email_list"), run("email_search", query="from:zebra"), run("email_show", message_id="m1"),
               run("email_send", to=[MARKER], subject="Hi", body="Hi"),  # two matches: the choices are private
               run("email_reply", sender=MARKER, body="Hi")]
    assert {json.loads(answer)["status"] for answer in refused} == {"failed"}
    waiting = run("email_reply", message_id="m1", body="Hi")
    assert json.loads(waiting)["status"] == "waiting"

    around = [handle_tool_call(name, {}) for name in (
        "jarvis_list_connectors", "jarvis_list_pending_approvals", "jarvis_list_executions",
        "jarvis_query_audit_logs")]
    # Who may be on the other end of an address isn't for a model either.
    texts = [json.loads(answer).get("text", "") for answer in refused[:3]] + [waiting, *around]
    assert not [text for text in texts if MARKER in text]
    assert not [answer for answer in refused if f"{MARKER}@example.com".lower() in answer.lower()]
    assert gmail.posts == []
