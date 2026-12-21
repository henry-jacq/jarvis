"""The assistant over REST and jarvis.client, the reply over /events, and `jarvis ask`."""

from __future__ import annotations

import argparse

import pytest
from fastapi.testclient import TestClient

from jarvis import cli
from jarvis.client import ApiError
from jarvis.engine.assistant.persona import get_persona
from jarvis.engine.assistant.service import wait_for_turn
from jarvis.kernel.events import AssistantReply, event_from_json
from jarvis.service.app import app
from tests.conftest import SERVICE_TOKEN
from tests.engine.assistant import scripted
from tests.engine.assistant.conftest import providers  # noqa: F401 - scripted models, no network

REPLY = "Evening, sir. Nothing on fire."


@pytest.fixture(autouse=True)
def answers(providers):  # noqa: F811
    scripted.SCRIPTS["primary"] = {"intent": "chat", "entities": {}, "confidence": 0.9, "reply": REPLY}


def _reply_events(ws, reply_id: str):
    while True:
        event = event_from_json(ws.receive_json())
        if isinstance(event, AssistantReply) and event.reply_id == reply_id:
            yield event
            if event.done:
                return


def test_ask_returns_ids_and_usage_is_summarised(service_client) -> None:
    client, _factory = service_client
    accepted = client.ask("Evening, Jarvis")
    assert accepted.conversation_id and accepted.reply_id
    assert wait_for_turn(accepted.reply_id, timeout=30)
    messages = client.conversation_messages(accepted.conversation_id)
    assert [m.role for m in messages] == ["user", "assistant"] and messages[1].content == REPLY
    usage = client.usage_summary()
    assert usage.month_calls == 1 and usage.by_provider[0].provider == "primary"
    assert usage.cap_inr == 1000.0 and not usage.cap_reached


def test_ask_validates_and_needs_a_real_conversation(service_client) -> None:
    client, _factory = service_client
    with pytest.raises(ApiError) as empty:
        client._post("/assistant/utterances", {"text": ""})
    assert empty.value.status_code == 422
    with pytest.raises(ApiError) as missing:
        client.ask("hello", conversation_id="no-such-conversation")
    assert missing.value.status_code == 404


def test_reply_streams_over_the_events_socket(service_client) -> None:
    client, _factory = service_client
    with TestClient(app).websocket_connect(f"/api/v1/events?token={SERVICE_TOKEN}") as ws:
        accepted = client.ask("Evening, Jarvis")
        events = list(_reply_events(ws, accepted.reply_id))
    assert [e.seq for e in events] == list(range(len(events)))
    assert "".join(e.delta for e in events) == REPLY
    assert events[-1].done and events[-1].intent == "chat"


def test_show_panel_reaches_the_client_with_the_panel_id(service_client) -> None:
    client, _factory = service_client
    scripted.SCRIPTS["primary"] = {"intent": "hud.show_panel", "entities": {"panel": "jobs"}, "reply": "Right."}
    with TestClient(app).websocket_connect(f"/api/v1/events?token={SERVICE_TOKEN}") as ws:
        final = list(_reply_events(ws, client.ask("Show me the jobs").reply_id))[-1]
    assert final.panel == "jobs" and final.outcome == get_persona().line("panel_shown", panel="Jobs")


def _ask_args(text: str) -> argparse.Namespace:
    return argparse.Namespace(text=text.split(), conversation=None, timeout=30.0)


def test_jarvis_ask_prints_the_streamed_reply_then_the_outcome(service_client, capsys) -> None:
    client, _factory = service_client
    scripted.SCRIPTS["primary"] = {"intent": "memory.remember", "entities": {"key": "city", "content": "Chennai"},
                                   "reply": "Very good, sir."}
    with TestClient(app).websocket_connect(f"/api/v1/events?token={SERVICE_TOKEN}") as ws:
        def events():
            while True:
                yield event_from_json(ws.receive_json())

        code = cli._ask(_ask_args("Remember that I live in Chennai"), client=client, events=events)
    out = capsys.readouterr().out
    assert code == 0
    assert out == f"Very good, sir.\n{get_persona().line('remembered')}\n"


def test_jarvis_ask_exits_nonzero_when_offline(service_client, capsys) -> None:
    from pydantic_ai.exceptions import ModelAPIError

    client, _factory = service_client
    scripted.SCRIPTS["primary"] = ModelAPIError("primary-model", "down")
    scripted.SCRIPTS["backup"] = ModelAPIError("backup-model", "down")
    with TestClient(app).websocket_connect(f"/api/v1/events?token={SERVICE_TOKEN}") as ws:
        def events():
            while True:
                yield event_from_json(ws.receive_json())

        code = cli._ask(_ask_args("Hello?"), client=client, events=events)
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out.strip() == get_persona().line("offline") and "error:" in captured.err
