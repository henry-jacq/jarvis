"""The desktop follows the engine service through a fake client: no network, no service."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from pydantic import JsonValue
from PySide6.QtCore import Qt
from PySide6.QtGui import QDesktopServices

from jarvis.client import ApiError, ServiceUnavailable
from jarvis.desktop.assistant import AskFailed, AskRequested
from jarvis.desktop.service_bridge import ServiceBridge
from jarvis.desktop.ui.browser import open_https
from jarvis.engine.schemas.assistant import UsageSummary, UtteranceAccepted
from jarvis.engine.schemas.connector import (
    ConnectorActionInfo,
    ConnectorActionResponse,
    ConnectorActivity,
    ConnectorInfo,
    ConnectorSignIn,
)
from jarvis.engine.schemas.execution import ApprovalRequestResponse
from jarvis.engine.schemas.job import JobResponse
from jarvis.engine.schemas.setting import AppSettingCreate, AppSettingResponse
from jarvis.kernel.events import (
    ApprovalDecision,
    ApprovalRequested,
    ApprovalResolved,
    AssistantReply,
    ConfirmationShown,
    ConnectorResult,
    ConnectorState,
    ConnectorStatus,
    Event,
    InputEvent,
    InputKind,
    InputSource,
    JobState,
    JobUpdate,
    Notice,
    ResultItem,
    ServiceState,
    ServiceStatus,
    UsageRecorded,
)

S = InputSource.MOCK
NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)


class FakeClient:
    """Stands in for jarvis.client.DesktopClient."""

    def __init__(self) -> None:
        self.approvals: list[ApprovalRequestResponse] = []
        self.jobs: list[JobResponse] = []
        self.stream: asyncio.Queue[Event | Exception] = asyncio.Queue()
        self.minted: list[str] = []
        self.decided: list[tuple[str, str, str | None]] = []
        self.fail_decide: Exception | None = None
        self.asked: list[tuple[str, str | None, str]] = []
        self.fail_ask: Exception | None = None
        self.usage_calls = 0
        self.closed = False
        self.infos: list[ConnectorInfo] = []
        self.fail_connectors: Exception | None = None
        self.sign_in_url = "https://accounts.google.com/o/oauth2/v2/auth?state=once"
        self.connected: list[str] = []
        self.activity: list[ConnectorActivity] = []
        self.runs: list[tuple[str, dict[str, JsonValue], str]] = []
        self.run_answer: ConnectorActionResponse | None = None
        #: The stored "send memories" value; None = never saved (404).
        self.stored: str | None = None
        self.fail_get: Exception | None = None
        self.fail_set: Exception | None = None
        self.saved: list[AppSettingCreate] = []
        #: The replay cursor of each connection, and an approval requested just before one opens.
        self.resumed_from: list[str | None] = []
        self.requested_while_connecting: ApprovalRequestResponse | None = None

    def pending_approvals(self) -> list[ApprovalRequestResponse]:
        return list(self.approvals)

    def list_jobs(self) -> list[JobResponse]:
        return list(self.jobs)

    def mint_confirm_token(self, approval_id: str) -> str:
        self.minted.append(approval_id)
        return f"token-{approval_id}"

    def decide_confirmed(self, execution_id, approval_id, decision, confirm_token=None, feedback=None):  # noqa: ANN001
        if self.fail_decide:
            raise self.fail_decide
        self.decided.append((approval_id, decision, confirm_token))
        return SimpleNamespace(status="COMPLETED")

    async def events(
        self, after: str | None = None, *, reconnect: bool = True,
        on_open: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncIterator[Event]:
        self.resumed_from.append(after)
        if self.requested_while_connecting is not None:
            self.approvals.append(self.requested_while_connecting)
        if on_open is not None:
            await on_open()
        while True:
            item = await self.stream.get()
            if isinstance(item, Exception):
                raise item
            yield item

    def close(self) -> None:
        self.closed = True

    def ask(self, text: str, conversation_id: str | None = None, source: str = "typed") -> UtteranceAccepted:
        self.asked.append((text, conversation_id, source))
        if self.fail_ask:
            raise self.fail_ask
        return UtteranceAccepted(conversation_id=conversation_id or f"conv{len(self.asked)}",
                                 reply_id=f"reply{len(self.asked)}")

    def usage_summary(self) -> UsageSummary:
        self.usage_calls += 1
        return UsageSummary(month_calls=self.usage_calls, cap_inr=None)

    # --- connectors and settings (jarvis.client, Phase 4) ---

    def connectors(self) -> list[ConnectorInfo]:
        if self.fail_connectors:
            raise self.fail_connectors
        return list(self.infos)

    def connect(self, connector_id: str) -> ConnectorSignIn:
        self.connected.append(connector_id)
        return ConnectorSignIn(connector_id=connector_id, url=self.sign_in_url)

    def disconnect(self, connector_id: str) -> ConnectorInfo:
        info = next(i for i in self.infos if i.id == connector_id)
        return info.model_copy(update={"state": "disconnected"})

    def connector_activity(self, connector_id: str, limit: int = 20) -> list[ConnectorActivity]:
        assert limit == 20
        return list(self.activity)

    def run_connector(
        self, name: str, args: dict[str, JsonValue], source: str = "rest",
    ) -> ConnectorActionResponse:
        self.runs.append((name, args, source))
        assert self.run_answer is not None
        return self.run_answer

    def get_setting(self, key: str) -> AppSettingResponse:
        assert key == "assistant.send_memories"
        if self.fail_get:
            raise self.fail_get
        if self.stored is None:
            raise ApiError(404, "Setting not found")
        return AppSettingResponse(id="s1", key=key, value=self.stored, created_at=NOW, updated_at=NOW)

    def set_setting(self, payload: AppSettingCreate) -> AppSettingResponse:
        if self.fail_set:
            raise self.fail_set
        self.saved.append(payload)
        self.stored = payload.value
        return AppSettingResponse(id="s1", **payload.model_dump(), created_at=NOW, updated_at=NOW)


def approval(approval_id: str = "ap1", on_screen: bool = False, tool: str = "send_note",
             **fields: object) -> ApprovalRequestResponse:
    return ApprovalRequestResponse.model_validate({
        "id": approval_id, "execution_id": "ex1", "request_type": "TOOL_EXECUTION", "tool_name": tool,
        "node_key": None, "on_screen_only": on_screen, "tool_args": {"text": "hi"}, "status": "PENDING",
        "reviewer_feedback": None, "created_at": NOW, "resolved_at": None, **fields})


async def settle(pump, check, seconds: float = 2.0) -> None:  # noqa: ANN001
    for _ in range(int(seconds / 0.02)):
        await pump(0.02)
        if check():
            return
    assert check(), "condition not reached"


@pytest.fixture
def live(make_stack):  # noqa: ANN001, ANN201
    stack = make_stack(live=True)
    stack.mock.detach()  # live mode has no demo source
    client = FakeClient()
    statuses: list[ServiceState] = []
    stack.bus.subscribe(ServiceStatus, lambda e: statuses.append(e.state))

    def start(ensure=lambda: "http://service", client_obj=client, usage_debounce=0.05) -> ServiceBridge:  # noqa: ANN001
        bridge = ServiceBridge(stack.bus, client_factory=lambda: client_obj, ensure=ensure, retry=(0.01, 0.02),
                               usage_debounce=usage_debounce)
        bridge.start()
        return bridge

    yield SimpleNamespace(stack=stack, hud=stack.hud, bus=stack.bus, client=client, statuses=statuses, start=start)


async def test_seeds_and_follows_the_stream(live, pump) -> None:  # noqa: ANN001
    live.client.jobs = [JobResponse(id="j1", metadata_info={"task": "Index the repo"}, job_type="IMMEDIATE",
                                    status="RUNNING", priority=0, attempts=1, max_attempts=3, scheduled_at=NOW,
                                    created_at=NOW, updated_at=NOW)]
    live.client.approvals = [approval("ap1")]
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")

    assert live.hud.property("serviceLabel") == "ONLINE"
    assert live.hud.jobs.rows()[0]["title"] == "Index the repo"
    assert live.hud.property("pendingApprovals") == 1

    await live.client.stream.put(JobUpdate(job_id="j1", title="Index the repo", state=JobState.SUCCEEDED))
    await live.client.stream.put(Notice(text="Index ready."))
    # Input from the network is never accepted: the service can't drive the HUD.
    await live.client.stream.put(InputEvent(kind=InputKind.DISMISS, source=S))
    await settle(pump, lambda: live.hud.jobs.rows()[0]["jobState"] == "succeeded")
    await settle(pump, lambda: any(r["text"] == "Index ready." for r in live.hud.notices.rows()))
    assert live.hud.property("expanded") is True  # opened for the approval; the remote DISMISS was ignored
    await bridge.stop()
    assert live.client.closed


async def test_offline_then_reconnecting_then_connected(live, pump) -> None:  # noqa: ANN001
    calls = {"n": 0}

    def flaky() -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise ServiceUnavailable("jarvis serve exited")
        return "http://service"

    bridge = live.start(ensure=flaky)
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    assert live.statuses[:2] == [ServiceState.CONNECTING, ServiceState.OFFLINE]
    assert ServiceState.RECONNECTING in live.statuses
    assert any("Engine offline" in r["text"] for r in live.hud.notices.rows())

    await live.client.stream.put(ConnectionError("stream lost"))
    await settle(pump, lambda: live.statuses[-1] is ServiceState.CONNECTED and live.statuses.count(ServiceState.CONNECTED) == 2)
    assert live.hud.property("serviceLabel") == "ONLINE"
    await bridge.stop()


async def test_on_screen_approval_mints_and_sends_a_confirm_token(live, pump) -> None:  # noqa: ANN001
    decisions: list[ApprovalDecision] = []
    shown: list[ConfirmationShown] = []
    live.bus.subscribe(ApprovalDecision, decisions.append)
    live.bus.subscribe(ConfirmationShown, shown.append)
    live.client.approvals = [approval("ap9", on_screen=True)]
    bridge = live.start()
    await settle(pump, lambda: live.client.minted == ["ap9"])  # minted as the sheet appeared

    assert live.hud.property("sheetVisible") is True
    assert live.hud.property("sheetFocus") == "reject"  # a stray Enter can't approve a spend
    assert [e.approval_id for e in shown] == ["ap9"]
    live.hud.key(Qt.Key.Key_Right.value, 0, False)  # switch to Approve
    live.hud.key(Qt.Key.Key_Return.value, 0, False)  # decide
    await settle(pump, lambda: live.client.decided == [("ap9", "APPROVED", "token-ap9")])
    await settle(pump, lambda: live.hud.property("sheetVisible") is False)
    assert live.hud.property("pendingApprovals") == 0
    assert any(r["text"] == "Approved: send_note." for r in live.hud.notices.rows())
    await bridge.stop()


async def test_generic_approval_needs_no_token_and_dismiss_defers(live, pump) -> None:  # noqa: ANN001
    live.client.approvals = [approval("ap2", tool="list_directory")]
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("sheetVisible") is True)
    assert live.hud.property("sheetFocus") == "approve"

    live.hud.key(Qt.Key.Key_Escape.value, 0, False)  # later: closes without deciding
    await settle(pump, lambda: live.hud.property("sheetVisible") is False)
    assert live.client.decided == [] and live.hud.property("pendingApprovals") == 1

    live.hud.showApprovals()
    live.hud.reject()
    await settle(pump, lambda: live.client.decided == [("ap2", "REJECTED", None)])
    assert live.client.minted == []
    await bridge.stop()


async def test_a_failed_decision_keeps_the_approval_pending(live, pump) -> None:  # noqa: ANN001
    live.client.approvals = [approval("ap3", tool="list_directory")]
    live.client.fail_decide = RuntimeError("409: already resolved")
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("sheetVisible") is True)
    live.hud.approve()
    assert live.hud.property("sheetBusy") is True
    await settle(pump, lambda: live.hud.property("sheetBusy") is False)
    assert live.hud.property("pendingApprovals") == 1
    assert any("Couldn't send the decision" in r["text"] for r in live.hud.notices.rows())
    # Resolved elsewhere (another client, or the service): the sheet follows the stream.
    await live.client.stream.put(ApprovalResolved(approval_id="ap3", execution_id="ex1", decision="REJECTED"))
    await settle(pump, lambda: live.hud.property("pendingApprovals") == 0)
    await bridge.stop()


async def test_an_approval_from_the_stream_opens_the_sheet(live, pump) -> None:  # noqa: ANN001
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    await live.client.stream.put(ApprovalRequested(approval_id="ap4", execution_id="ex4", request_type="NODE_APPROVAL",
                                                   node_key="review"))
    await settle(pump, lambda: live.hud.property("sheetVisible") is True)
    assert live.hud.property("approval")["label"] == "step review"
    await bridge.stop()


async def test_reconnecting_resumes_after_the_last_event_the_service_kept(live, pump) -> None:  # noqa: ANN001
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    kept = Notice(text="Index ready.")
    await live.client.stream.put(kept)
    await live.client.stream.put(ConnectorResult(connector_id="calendar", action="calendar_list", title="Today",
                                                 items=[ResultItem(title="Dentist")], private=True))
    await live.client.stream.put(ConnectionError("stream lost"))
    await settle(pump, lambda: len(live.client.resumed_from) == 2)
    assert live.client.resumed_from == [None, kept.id]  # the private result isn't in the service's history
    await bridge.stop()


async def test_an_approval_requested_while_the_stream_opens_is_shown(live, pump) -> None:  # noqa: ANN001
    live.client.requested_while_connecting = approval("ap5", tool="list_directory")
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("sheetVisible") is True)
    assert live.hud.property("pendingApprovals") == 1
    await bridge.stop()


async def test_the_same_approval_twice_is_shown_once(live, pump) -> None:  # noqa: ANN001
    live.client.approvals = [approval("ap6", tool="list_directory")]
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("sheetVisible") is True)
    again = ApprovalRequested(approval_id="ap6", execution_id="ex1", request_type="TOOL_EXECUTION",
                              tool_name="something_else")
    await live.client.stream.put(again)
    await live.client.stream.put(Notice(text="After the repeat."))
    await settle(pump, lambda: any(r["text"] == "After the repeat." for r in live.hud.notices.rows()))
    assert live.hud.property("pendingApprovals") == 1
    assert live.hud.property("approval")["label"] == "list_directory"  # what the sheet shows never changes
    assert sum("Approval needed" in r["text"] for r in live.hud.notices.rows()) == 1
    await bridge.stop()


# --- the command box and the Usage panel -------------------------------------------------------


async def test_asks_keep_the_conversation_and_replies_stream_back(live, pump) -> None:  # noqa: ANN001
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    assert live.hud.submit("what's running")
    await settle(pump, lambda: len(live.client.asked) == 1)
    assert live.client.asked[0] == ("what's running", None, "typed")
    assert bridge.conversation_id == "conv1"

    # The reply arrives over the event stream (AssistantReply is on the allowlist).
    await live.client.stream.put(AssistantReply(conversation_id="conv1", reply_id="reply1", seq=0, delta="Nothing,"))
    await live.client.stream.put(AssistantReply(conversation_id="conv1", reply_id="reply1", seq=1, delta=" sir.",
                                                done=True, intent="job.list"))
    await settle(pump, lambda: live.hud.property("lastReply") == "Nothing, sir.")

    assert live.hud.submit("and yesterday?")
    await settle(pump, lambda: len(live.client.asked) == 2)
    assert live.client.asked[1][1] == "conv1"  # same conversation for the session

    live.hud.newConversation()
    assert live.hud.submit("hello")
    await settle(pump, lambda: len(live.client.asked) == 3)
    assert live.client.asked[2][1] is None  # a new conversation
    assert bridge.conversation_id == "conv3"
    await bridge.stop()


async def test_a_failed_ask_comes_back_to_the_box(live, pump) -> None:  # noqa: ANN001
    live.client.fail_ask = RuntimeError("503: assistant unavailable")
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    live.hud.submit("hello")
    await settle(pump, lambda: live.hud.property("commandError") != "")
    assert live.hud.property("commandError") == "Not sent: 503: assistant unavailable"
    assert live.hud.property("commandBoxOpen") is True
    assert bridge.conversation_id is None
    await bridge.stop()


async def test_asking_while_offline_fails_at_once(live, pump) -> None:  # noqa: ANN001
    failed: list[AskFailed] = []
    live.bus.subscribe(AskFailed, failed.append)

    def down() -> str:
        raise ServiceUnavailable("not running")

    bridge = live.start(ensure=down)
    await settle(pump, lambda: live.hud.property("serviceState") == "offline")
    live.bus.emit(AskRequested(text="hello"))  # e.g. voice, which doesn't check the chip
    await settle(pump, lambda: bool(failed))
    assert failed[0].detail == "Service offline" and live.client.asked == []
    await bridge.stop()


async def test_usage_loads_on_open_and_refreshes_debounced(live, pump) -> None:  # noqa: ANN001
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    for _ in range(3):  # panel closed: recorded usage doesn't fetch
        await live.client.stream.put(UsageRecorded(provider="gemini", model="flash"))
    await pump(0.15)
    assert live.client.usage_calls == 0

    live.hud.showPanel("usage")
    await settle(pump, lambda: live.hud.property("usage")["loaded"] is True)
    assert live.client.usage_calls == 1

    for _ in range(5):  # a burst folds into one fetch
        await live.client.stream.put(UsageRecorded(provider="gemini", model="flash", cost_inr=0.5))
    await settle(pump, lambda: live.client.usage_calls == 2)
    await pump(0.2)
    assert live.client.usage_calls == 2
    assert live.hud.property("usage")["monthCalls"] == 2
    await bridge.stop()


# --- connectors ---------------------------------------------------------------------------------


def connector(cid: str = "calendar", state: str = "disconnected", **fields: object) -> ConnectorInfo:
    listing = ConnectorActionInfo(name=f"{cid}_list", title="List", description="", effect="none", private=True,
                                  input_schema={})
    return ConnectorInfo.model_validate({
        "id": cid, "name": cid.title(), "description": "Your events.", "tier": "api", "state": state,
        "detail": "Google", "needs_sign_in": True, "hosts": ["www.googleapis.com"], "opens": ["accounts.google.com"],
        "actions": [listing], **fields})


@pytest.fixture
def opened(monkeypatch) -> list[str]:  # noqa: ANN001
    """Every address the browser was asked to open. Nothing really opens."""
    urls: list[str] = []
    monkeypatch.setattr(QDesktopServices, "openUrl", lambda url: urls.append(url.toString()) or True)
    return urls


async def connected(live, pump) -> ServiceBridge:  # noqa: ANN001
    bridge = live.start()
    await settle(pump, lambda: live.hud.property("serviceState") == "connected")
    return bridge


def noticed(live, text: str) -> bool:  # noqa: ANN001
    return any(text in r["text"] for r in live.hud.notices.rows())


async def test_seeds_connectors_with_their_details(live, pump) -> None:  # noqa: ANN001
    live.client.infos = [connector(), connector("system", "connected", tier="local", needs_sign_in=False)]
    bridge = await connected(live, pump)
    rows = {r["connectorId"]: r for r in live.hud.connectors.rows()}
    assert rows["calendar"]["needsSignIn"] is True and rows["system"]["connState"] == "connected"
    live.client.activity = [ConnectorActivity(at=datetime.now(UTC), kind="action", summary="Listed events")]
    live.hud.openConnector("calendar")
    await settle(pump, lambda: len(live.hud.property("connectorDetail")["activity"]) == 1)
    detail = live.hud.property("connectorDetail")
    assert detail["hosts"] == ["www.googleapis.com"] and detail["opens"] == ["accounts.google.com"]
    assert detail["activity"][0]["summary"] == "Listed events"

    await live.client.stream.put(ConnectorStatus(connector_id="calendar", name="Calendar", tier="api",
                                                 state=ConnectorState.CONNECTED, needs_sign_in=True))
    await settle(pump, lambda: live.hud.property("connectorDetail")["connState"] == "connected")
    assert live.hud.property("connectorDetail")["hosts"] == ["www.googleapis.com"]  # kept from the seed
    await bridge.stop()


async def test_a_service_without_connectors_still_connects(live, pump) -> None:  # noqa: ANN001
    live.client.fail_connectors = ApiError(404, "Not Found")
    live.client.approvals = [approval("ap1")]
    bridge = await connected(live, pump)
    assert live.hud.property("pendingApprovals") == 1 and live.hud.connectors.rows() == []
    await bridge.stop()


async def test_seeds_an_approval_with_its_preview_and_expiry(live, pump) -> None:  # noqa: ANN001
    expires = (datetime.now(UTC) + timedelta(minutes=10)).replace(tzinfo=None)  # as SQLite gives it back
    preview = {"title": "Send this email?", "fields": [{"label": "To", "value": "priya@example.com"}], "body": "Hi."}
    live.client.approvals = [approval("ap1", on_screen=True, tool="email_send", preview=preview, expires_at=expires)]
    bridge = await connected(live, pump)
    shown = live.hud.property("approval")
    assert shown["title"] == "Send this email?" and shown["body"] == "Hi."
    assert shown["fields"] == [{"label": "To", "value": "priya@example.com"}]
    assert shown["expires"].endswith(" IST") and live.hud.property("sheetExpired") is False
    await bridge.stop()


async def test_results_are_accepted_from_the_stream(live, pump) -> None:  # noqa: ANN001
    bridge = await connected(live, pump)
    await live.client.stream.put(ConnectorResult(connector_id="calendar", action="calendar_list", title="Today",
                                                 items=[ResultItem(title="Dentist")], private=True))
    await settle(pump, lambda: live.hud.property("resultVisible") is True)
    assert live.hud.property("result")["rows"][0]["title"] == "Dentist"
    await bridge.stop()


async def test_connect_opens_the_sign_in_page(live, pump, opened) -> None:  # noqa: ANN001
    live.client.infos = [connector()]
    bridge = await connected(live, pump)
    live.hud.openConnector("calendar")
    live.hud.toggleConnection()
    assert live.hud.property("connectorDetail")["busy"] is True
    await settle(pump, lambda: live.hud.property("connectorDetail")["busy"] is False)
    assert live.client.connected == ["calendar"] and opened == [live.client.sign_in_url]
    assert noticed(live, "Finish signing in") and not noticed(live, "state=once")  # the address isn't shown
    await bridge.stop()


@pytest.mark.parametrize("url", ["http://accounts.google.com/auth", "file:///C:/Windows/System32/calc.exe",
                                 "javascript:alert(1)", "ms-settings:", "https://", "",
                                 "https://accounts.google.com@evil.example/x"])
async def test_connect_refuses_anything_but_https(live, pump, opened, url: str) -> None:  # noqa: ANN001
    live.client.infos, live.client.sign_in_url = [connector()], url
    bridge = await connected(live, pump)
    live.hud.openConnector("calendar")
    live.hud.toggleConnection()
    await settle(pump, lambda: live.hud.property("connectorDetail")["busy"] is False)
    assert opened == [] and noticed(live, "Couldn't open the sign-in page")
    assert open_https(url) is False
    await bridge.stop()


async def test_disconnect_shows_the_new_state(live, pump) -> None:  # noqa: ANN001
    live.client.infos = [connector(state="connected")]
    bridge = await connected(live, pump)
    live.hud.openConnector("calendar")
    live.hud.toggleConnection()
    await settle(pump, lambda: live.hud.property("connectorDetail")["connState"] == "disconnected")
    await settle(pump, lambda: noticed(live, "Calendar disconnected."))
    assert live.hud.property("connectorDetail")["busy"] is False
    await bridge.stop()


async def test_actions_run_from_the_panel(live, pump) -> None:  # noqa: ANN001
    live.client.infos = [connector()]
    bridge = await connected(live, pump)
    toasts: list[str] = []
    live.hud.noticeShown.connect(lambda text, _level: toasts.append(text))
    live.hud.openConnector("calendar")

    def answer(status: str, **fields: object) -> ConnectorActionResponse:
        return ConnectorActionResponse.model_validate({
            "status": status, "connector_id": "calendar", "action": "calendar_list", **fields})

    live.client.run_answer = answer("done", text="Dentist at 3, sir.", private=True)
    live.hud.runAction("calendar_list")
    await settle(pump, lambda: toasts == ["Dentist at 3, sir."])
    assert live.client.runs == [("calendar_list", {}, "desktop")]
    assert not noticed(live, "Dentist")  # private: shown once, listed nowhere

    live.client.run_answer = answer("waiting", approval_id="ap1")
    live.hud.runAction("calendar_list")
    await settle(pump, lambda: len(live.client.runs) == 2)
    live.client.run_answer = answer("failed", error="Not signed in.")
    live.hud.runAction("calendar_list")
    await settle(pump, lambda: noticed(live, "Not signed in."))
    assert toasts == ["Dentist at 3, sir.", "Not signed in."]  # waiting says nothing: the sheet opens
    await bridge.stop()


# --- the "send memories" switch ---------------------------------------------------------------


async def test_the_memory_switch_reads_and_saves_the_engine_setting(live, pump) -> None:  # noqa: ANN001
    bridge = await connected(live, pump)
    await settle(pump, lambda: live.hud.property("memoriesLabel") == "On")  # never saved: 404 means on
    live.hud.toggleMemories()
    await settle(pump, lambda: live.hud.property("memoriesLabel") == "Off")
    saved = live.client.saved[0]
    assert (saved.key, saved.value, saved.category, saved.data_type) == (
        "assistant.send_memories", "false", "assistant", "boolean")
    live.client.stored = "TRUE"  # changed elsewhere: opening Settings reads it again
    live.hud.showPanel("settings")
    await settle(pump, lambda: live.hud.property("memoriesLabel") == "On")
    await bridge.stop()


async def test_a_failed_save_reverts_with_a_notice(live, pump) -> None:  # noqa: ANN001
    live.client.stored = "true"
    live.client.fail_set = ApiError(500, "disk full")
    bridge = await connected(live, pump)
    await settle(pump, lambda: live.hud.property("memoriesLabel") == "On")
    live.hud.toggleMemories()
    assert live.hud.property("memoriesLabel") == "Saving…"
    await settle(pump, lambda: noticed(live, "Setting not saved: disk full"))
    await settle(pump, lambda: live.hud.property("memoriesLabel") == "On")
    assert live.hud.property("memoriesReady") is True
    await bridge.stop()


async def test_an_unreadable_setting_is_never_guessed(live, pump) -> None:  # noqa: ANN001
    live.client.fail_get = ApiError(500, "boom")
    bridge = await connected(live, pump)
    await pump(0.1)
    assert live.hud.property("memoriesLabel") == "Unavailable" and live.hud.property("memoriesReady") is False
    live.hud.toggleMemories()
    await pump(0.05)
    assert live.client.saved == []
    await bridge.stop()
