"""Mail is for the owner's screen and voice: none of it is logged, stored, replayed or sent to a model."""

from __future__ import annotations

import logging

import httpx
import pytest

from jarvis.engine.assistant import service
from jarvis.engine.connectors.service import RECENT
from jarvis.engine.models.conversations import Message
from jarvis.engine.models.executions import Execution, ExecutionApprovalRequest
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.policy.confirm import CONFIRM_TOKENS
from jarvis.kernel.events import AssistantReply, ConnectorResult
from tests.engine.assistant import scripted
from tests.engine.connectors import fake_gmail

#: One marker for each part of a message, so a leak says where it came from.
SENDER, SUBJECT, BODY = "ZEBRA-7731-sender", "ZEBRA-7731-subject", "ZEBRA-7731-body"
MARKER = "ZEBRA-7731"


@pytest.fixture
def gmail(monkeypatch) -> fake_gmail.FakeGmail:
    RECENT.forget()
    fake = fake_gmail.install(monkeypatch)
    fake.add("m1", f"{SENDER} <{SENDER}@example.com>", SUBJECT, BODY, snippet=BODY, reply_to="desk@example.net")
    return fake


def stored(jarvis) -> str:
    """Every row private mail could have ended up in."""
    jarvis.db.expire_all()
    return "\n".join(str({column.name: getattr(row, column.name) for column in model.__table__.columns})
                     for model in (AuditEvent, Execution, ExecutionApprovalRequest, Message)
                     for row in jarvis.db.query(model))


def test_mail_leaves_no_trace(jarvis, bus, gmail, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    scripted.SCRIPTS["primary"] = [
        {"intent": "email.list", "reply": "One moment, sir."},
        {"intent": "email.show", "entities": {"number": 1}, "reply": ""},
        {"intent": "email.reply", "entities": {"body": "Fine by me."}, "reply": "Very good, sir."},
        {"intent": "email.search", "entities": {"query": "from:nobody"}, "reply": ""},
        {"intent": "chat", "reply": "Yes, sir."},
    ]
    conversation = None
    for text in ("Any mail?", "Open the first one", "Reply that it's fine", "Any from nobody?", "Thanks"):
        accepted = service.accept_utterance(jarvis, text, conversation, background=False)
        conversation = accepted.conversation_id
    [waiting] = jarvis.pending_approvals()
    finals = [event for event in bus.events if isinstance(event, AssistantReply) and event.done]
    assert SUBJECT in finals[0].outcome and SENDER in finals[1].outcome  # the owner did see it
    shown = [event for event in bus.events if isinstance(event, ConnectorResult)]
    assert shown[1].items[0].detail == BODY

    token = CONFIRM_TOKENS.mint(waiting.id)
    sent = jarvis.decide_approval(waiting.execution_id, waiting.id, "APPROVED", confirm_token=token)
    assert sent.status == "COMPLETED" and len(gmail.posts) == 1
    assert len(scripted.PROMPTS) == 5 and "Open the first one" in scripted.PROMPTS[-1]  # the history is sent
    assert MARKER not in "".join(scripted.PROMPTS)
    assert MARKER not in stored(jarvis) and "desk@example.net" not in stored(jarvis)
    assert MARKER not in repr([event for event in bus.events if event.replayable])
    assert MARKER not in caplog.text


@pytest.mark.parametrize("answer", [
    httpx.Response(500, text=MARKER),
    httpx.Response(403, text=MARKER),
    httpx.Response(200, text=f'{{"messages": "{MARKER}"}}'),
])
def test_failures_and_searches_do_not_quote_mail(jarvis, gmail, caplog, answer) -> None:
    caplog.set_level(logging.DEBUG)
    found = jarvis.run_connector_action("email_search", {"query": f"from:{SENDER}"}, source="assistant")
    assert found.status == "done" and found.items
    gmail.fault = lambda request: answer
    failed = jarvis.run_connector_action("email_search", {"query": f"from:{SENDER}"}, source="assistant")
    assert failed.status == "failed" and MARKER not in failed.model_dump_json()
    assert MARKER not in stored(jarvis) and MARKER not in caplog.text
