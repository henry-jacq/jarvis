"""The single action path: what runs at once, what waits for the sheet, and what never leaks."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from jarvis.engine.connectors import runtime
from jarvis.engine.connectors.base import NeedsSignIn, OutcomeUnknown
from jarvis.engine.connectors.service import APPROVAL_TTL, ConnectorService
from jarvis.engine.facade import NotFound
from jarvis.engine.models.executions import Execution, ExecutionApprovalRequest
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.policy.confirm import CONFIRM_TOKENS, ConfirmationRequired
from jarvis.engine.workflows.workflow_executor import StaticWorkflowExecutor
from jarvis.kernel.events import ApprovalRequested, ApprovalResolved, ConnectorResult
from tests.engine.connectors.conftest import MARKER, approve

SEND = {"to": "Priya", "body": f"Running late. {MARKER}"}


def approvals(jarvis) -> list[ExecutionApprovalRequest]:
    return jarvis.db.query(ExecutionApprovalRequest).all()


def everything_stored(jarvis) -> str:
    """Every row a private value could have ended up in."""
    rows = []
    for model in (Execution, ExecutionApprovalRequest, AuditEvent):
        for row in jarvis.db.query(model).all():
            rows.append({c.name: getattr(row, c.name) for c in model.__table__.columns})
    return json.dumps(rows, default=str)


# ── effect none ──────────────────────────────────────────────────────────

def test_an_action_without_effect_runs_at_once_and_is_audited(jarvis, bus, mock) -> None:
    done = jarvis.run_connector_action("mock_note", {"text": "hello"}, source="cli")
    assert done.status == "done" and mock.done == [("note", {"text": "hello"})]
    assert approvals(jarvis) == [] and bus.of(ConnectorResult) == []  # the CLI shows its own answer
    entry = jarvis.connector_activity("mock")[0]
    assert (entry.kind, entry.summary, entry.ok) == ("action", "Write a note: done", True)


def test_the_hud_gets_results_for_the_assistant(jarvis, bus, mock) -> None:
    jarvis.run_connector_action("mock_list", source="assistant")
    [shown] = bus.of(ConnectorResult)
    assert shown.private and shown.items[0].detail == MARKER and shown.execution_id is None
    assert ConnectorResult.record is False  # never kept in the replay log


def test_missing_details_and_unknown_names_are_refused(jarvis, mock) -> None:
    missing = jarvis.run_connector_action("mock_note", {})
    assert missing.status == "failed" and "text" in missing.text
    extra = jarvis.run_connector_action("mock_note", {"text": "x", "sudo": "yes"})
    assert extra.status == "failed" and mock.done == []
    with pytest.raises(NotFound):
        jarvis.run_connector_action("mock_teleport")


# ── effects wait for the sheet ───────────────────────────────────────────

@pytest.mark.parametrize(("name", "args"), [
    ("mock_send", SEND), ("mock_buy", {"item": "Tea", "price_inr": 90}), ("mock_wipe", {})])
@pytest.mark.parametrize("source", ["assistant", "desktop", "cli", "rest", "mcp", "agent"])
def test_every_effect_waits_whoever_asks(jarvis, bus, mock, name, args, source) -> None:
    waiting = jarvis.run_connector_action(name, args, source=source)
    assert waiting.status == "waiting" and mock.done == []
    [asked] = bus.of(ApprovalRequested)
    assert asked.on_screen_only and asked.title and asked.summary == ""

    for token in (None, "made-up", CONFIRM_TOKENS.mint("another-approval")):
        with pytest.raises(ConfirmationRequired):
            jarvis.decide_approval(waiting.execution_id, waiting.approval_id, "APPROVED", confirm_token=token)
    assert mock.done == []


def test_the_sheet_shows_exactly_what_will_be_sent(jarvis, bus, mock) -> None:
    body = "Line one.\n" * 200 + "The very end."
    waiting = jarvis.run_connector_action("mock_send", {"to": "Priya", "body": body})
    [asked] = bus.of(ApprovalRequested)
    assert [(f.label, f.value) for f in asked.fields] == [("To", "priya@example.com")]  # the address, not "Priya"
    assert asked.body == body
    assert timedelta(minutes=14) < asked.expires_at - datetime.now(UTC) <= APPROVAL_TTL

    done = approve(jarvis, waiting)
    assert done.status == "COMPLETED"
    assert mock.done == [("send", {"to": "priya@example.com", "body": body})]
    [result] = bus.of(ConnectorResult)
    assert result.ok and result.execution_id == waiting.execution_id
    assert [e.decision for e in bus.of(ApprovalResolved)] == ["APPROVED"]


def test_a_confirmed_action_runs_once(jarvis, factory, mock) -> None:
    waiting = jarvis.run_connector_action("mock_buy", {"item": "Tea", "price_inr": 90})
    second_view = factory()  # another request, holding the approval while it is still pending
    stale = second_view.get(ExecutionApprovalRequest, waiting.approval_id)
    assert stale.status == "PENDING"
    second_view.expunge(stale)

    approve(jarvis, waiting)
    with pytest.raises(ValueError, match="already resolved"):
        approve(jarvis, waiting)
    second_view.add(stale)
    with pytest.raises(ValueError, match="already resolved"):
        ConnectorService(second_view, jarvis.bus).decide(stale, "APPROVED", confirmed=True)
    second_view.close()
    assert len(mock.done) == 1


def test_rejecting_needs_no_token_and_does_nothing(jarvis, mock) -> None:
    waiting = jarvis.run_connector_action("mock_send", SEND)
    dropped = jarvis.decide_approval(waiting.execution_id, waiting.approval_id, "REJECTED")
    assert dropped.status == "CANCELLED" and mock.done == []


def test_nothing_below_the_facade_approves_one(jarvis, mock) -> None:
    waiting = jarvis.run_connector_action("mock_send", SEND)
    [approval] = approvals(jarvis)
    with pytest.raises(PermissionError):
        ConnectorService(jarvis.db, jarvis.bus).decide(approval, "APPROVED")
    with pytest.raises(ValueError, match="through the facade"):
        StaticWorkflowExecutor(jarvis.db).resume_execution(
            waiting.execution_id, waiting.approval_id, "APPROVED", confirmed=True)
    assert mock.done == [] and approval.status == "PENDING"


def test_a_request_expires(jarvis, bus, mock) -> None:
    waiting = jarvis.run_connector_action("mock_send", SEND)
    fresh = jarvis.run_connector_action("mock_send", SEND)
    old = jarvis.db.get(ExecutionApprovalRequest, waiting.approval_id)
    old.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    jarvis.db.commit()
    with pytest.raises(ValueError, match="EXPIRED"):
        approve(jarvis, waiting)
    assert mock.done == [] and jarvis.expire_approvals() == 0
    assert jarvis.get_execution(waiting.execution_id).status == "CANCELLED"
    assert [e.decision for e in bus.of(ApprovalResolved)] == ["EXPIRED"]
    assert [a.id for a in jarvis.pending_approvals()] == [fresh.approval_id]


# ── failures ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("error", "phrase"), [
    (OutcomeUnknown("check Sent before trying again."), "can't be certain"),
    (httpx.ReadTimeout("slow"), "can't be certain"),
    (KeyError(MARKER), "can't be certain"),  # anything unexpected may have happened after sending
    (httpx.ConnectError("down"), "couldn't reach Mock"),  # never left the machine
    (NeedsSignIn(""), "sign in"),
])
def test_a_failed_send_is_never_retried_and_says_what_is_known(jarvis, bus, mock, monkeypatch, error, phrase) -> None:
    calls = []

    def act(self, action, args):
        calls.append(action.id)
        raise error

    monkeypatch.setattr(mock, "act", act)
    waiting = jarvis.run_connector_action("mock_send", SEND)
    assert approve(jarvis, waiting).status == "FAILED"
    [result] = bus.of(ConnectorResult)
    assert not result.ok and phrase in result.text and MARKER not in result.text
    assert calls == ["send"]


def test_a_slip_after_sending_still_reads_as_done(jarvis, bus, mock, monkeypatch) -> None:
    from jarvis.engine.connectors.base import ActionResult, Say

    monkeypatch.setattr(mock, "act", lambda self, action, args: ActionResult(Say("no_such_line")))
    assert approve(jarvis, jarvis.run_connector_action("mock_send", SEND)).status == "COMPLETED"
    assert bus.of(ConnectorResult)[0].ok


def test_links_and_hosts_outside_the_manifest_are_blocked(jarvis, mock, monkeypatch) -> None:
    opened: list[str] = []
    monkeypatch.setattr(runtime, "current", replace(
        runtime.current, open_link=opened.append,
        transport=lambda: httpx.MockTransport(lambda request: httpx.Response(204))))

    def elsewhere(self, action, args):
        self.ctx.http().get("https://api.example.com/v1/ok?q=private")
        self.ctx.open_link("https://example.com/shown")
        self.ctx.http().get("https://evil.example.net/")

    monkeypatch.setattr(mock, "act", elsewhere)
    assert jarvis.run_connector_action("mock_note", {"text": "x"}).error == "blocked by the manifest"
    monkeypatch.setattr(mock, "act", lambda self, action, args: self.ctx.open_link("https://evil.example.net/"))
    assert jarvis.run_connector_action("mock_note", {"text": "x"}).error == "blocked by the manifest"
    assert opened == ["https://example.com/shown"]
    contacted = [entry.summary for entry in jarvis.connector_activity("mock") if entry.kind == "request"]
    assert contacted == ["GET api.example.com/v1/ok → 204"]


# ── private data ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("source", ["mcp", "agent", "something-new"])
def test_private_results_never_go_to_a_model(jarvis, bus, mock, source) -> None:
    refused = jarvis.run_connector_action("mock_list", source=source)
    assert refused.status == "failed" and refused.items == [] and MARKER not in refused.model_dump_json()
    assert bus.of(ConnectorResult) == []


def test_a_private_question_back_is_not_shown_to_a_model(jarvis, mock) -> None:
    args = {"to": "Quentin", "body": "hi"}
    assert "Quentin's address" in jarvis.run_connector_action("mock_send", args, source="assistant").text
    assert "Quentin" not in jarvis.run_connector_action("mock_send", args, source="mcp").text


@pytest.mark.parametrize("ending", ["APPROVED", "REJECTED", "EXPIRED", "FAILED"])
def test_nothing_private_is_kept(jarvis, mock, monkeypatch, caplog, ending) -> None:
    caplog.set_level(logging.DEBUG)
    jarvis.run_connector_action("mock_list", source="assistant")
    if ending == "FAILED":
        def broken(self, action, args):
            raise RuntimeError(args.body)

        monkeypatch.setattr(mock, "act", broken)
    waiting = jarvis.run_connector_action("mock_send", SEND)
    if ending == "REJECTED":
        jarvis.decide_approval(waiting.execution_id, waiting.approval_id, "REJECTED")
    elif ending == "EXPIRED":
        approvals(jarvis)[0].expires_at = datetime.now(UTC) - timedelta(seconds=1)
        jarvis.db.commit()
        assert jarvis.expire_approvals() == 1
    else:
        approve(jarvis, waiting)
    jarvis.db.expire_all()
    stored = everything_stored(jarvis)
    assert MARKER not in stored and "priya@example.com" not in stored
    assert MARKER not in caplog.text
