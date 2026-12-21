"""The desktop follows the engine service through a fake client: no network, no service."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from PySide6.QtCore import Qt

from jarvis.client import ServiceUnavailable
from jarvis.desktop.assistant import AskFailed, AskRequested
from jarvis.desktop.service_bridge import ServiceBridge
from jarvis.engine.schemas.assistant import UsageSummary, UtteranceAccepted
from jarvis.kernel.events import (
    ApprovalDecision,
    ApprovalRequested,
    ApprovalResolved,
    AssistantReply,
    ConfirmationShown,
    InputEvent,
    InputKind,
    InputSource,
    JobState,
    JobUpdate,
    Notice,
    ServiceState,
    ServiceStatus,
    UsageRecorded,
)

S = InputSource.MOCK


class FakeClient:
    """Stands in for jarvis.client.DesktopClient."""

    def __init__(self) -> None:
        self.approvals: list[Any] = []
        self.jobs: list[Any] = []
        self.stream: asyncio.Queue[Any] = asyncio.Queue()
        self.minted: list[str] = []
        self.decided: list[tuple[str, str, str | None]] = []
        self.fail_decide: Exception | None = None
        self.asked: list[tuple[str, str | None, str]] = []
        self.fail_ask: Exception | None = None
        self.usage_calls = 0
        self.closed = False

    def pending_approvals(self) -> list[Any]:
        return list(self.approvals)

    def list_jobs(self) -> list[Any]:
        return list(self.jobs)

    def mint_confirm_token(self, approval_id: str) -> str:
        self.minted.append(approval_id)
        return f"token-{approval_id}"

    def decide_confirmed(self, execution_id, approval_id, decision, confirm_token=None, feedback=None):  # noqa: ANN001
        if self.fail_decide:
            raise self.fail_decide
        self.decided.append((approval_id, decision, confirm_token))
        return SimpleNamespace(status="COMPLETED")

    async def events(self, after: str | None = None, *, reconnect: bool = True):  # noqa: ANN201
        while True:
            item = await self.stream.get()
            if isinstance(item, Exception):
                raise item
            yield item

    def close(self) -> None:
        self.closed = True

    def ask(self, text: str, conversation_id: str | None = None, source: str = "typed") -> Any:
        self.asked.append((text, conversation_id, source))
        if self.fail_ask:
            raise self.fail_ask
        return UtteranceAccepted(conversation_id=conversation_id or f"conv{len(self.asked)}",
                                 reply_id=f"reply{len(self.asked)}")

    def usage_summary(self) -> Any:
        self.usage_calls += 1
        return UsageSummary(month_calls=self.usage_calls, cap_inr=None)


def approval(approval_id: str = "ap1", on_screen: bool = False, tool: str = "send_note") -> SimpleNamespace:
    return SimpleNamespace(id=approval_id, execution_id="ex1", request_type="TOOL_EXECUTION", tool_name=tool,
                           node_key=None, on_screen_only=on_screen, tool_args={"text": "hi"})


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
    live.client.jobs = [SimpleNamespace(id="j1", metadata_info={"task": "Index the repo"}, job_type="IMMEDIATE",
                                        status="RUNNING", error=None)]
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
