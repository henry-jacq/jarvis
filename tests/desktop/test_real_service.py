"""The real HUD and bridge against the real engine service, on a loopback port.

The database is temporary, the model is scripted and the connector is a pretend one, so nothing
leaves the machine. `test_service_bridge.py` covers the bridge's own rules with a fake client.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import ClassVar

import pytest
import uvicorn
from PySide6.QtCore import Qt
from sqlalchemy.orm import Session, sessionmaker

import jarvis.engine.llm.providers  # noqa: F401 - takes seconds, so load it before any timed wait
from jarvis.client import DesktopClient, JarvisClient
from jarvis.desktop.assistant import AskAccepted
from jarvis.desktop.service_bridge import ServiceBridge
from jarvis.desktop.ui.bridge import HudBridge
from jarvis.engine import domain_events
from jarvis.engine.assistant.service import wait_for_turn
from jarvis.engine.connectors import registry
from jarvis.engine.connectors.base import Status
from jarvis.engine.connectors.mock import MockConnector
from jarvis.engine.facade import Jarvis
from jarvis.engine.memory.sharing import memories_may_be_sent
from jarvis.engine.models.executions import ExecutionApprovalRequest
from jarvis.engine.policy.confirm import CONFIRM_TOKENS
from jarvis.engine.schemas.setting import AppSettingCreate
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import ApprovalDecision, ConnectorState, Event, Notice, ResultItem
from jarvis.service.app import app
from tests.conftest import SERVICE_TOKEN
from tests.desktop.conftest import Stack
from tests.desktop.test_service_bridge import settle
from tests.engine.assistant import scripted
from tests.engine.assistant.conftest import providers  # noqa: F401 - scripted models, no network

Pump = Callable[[float], Awaitable[None]]

MARKER = "ZEBRA-7731"
SIGN_IN_PAGE = "https://accounts.google.com/o/oauth2/v2/auth?state=once"
#: Long enough that the sheet has to be scrolled.
BODY = "\n".join([*(f"Line {i} of the letter." for i in range(80)), "PS: bring the spare cable."])
SENT = ("send", {"to": "priya@example.com", "body": BODY})


class Letters(MockConnector):
    """The mock connector with a pretend sign-in and a send the assistant can reach."""

    manifest = replace(MockConnector.manifest, auth="google", actions=tuple(
        replace(action, intent="system.status", guide="A stand-in intent.") if action.id == "send" else action
        for action in MockConnector.manifest.actions))
    signed_in: ClassVar[bool] = False
    #: What the sign-in calls once the owner is done in the browser.
    announce: ClassVar[Callable[[], None]]

    def status(self) -> Status:
        return Status(ConnectorState.CONNECTED if self.signed_in else ConnectorState.DISCONNECTED)

    def authenticate(self) -> str:
        Letters.announce = self.ctx.status_changed
        return SIGN_IN_PAGE

    def disconnect(self) -> None:
        Letters.signed_in = False


@dataclass
class Desk:
    """The HUD, its bridge, and a second client standing for anything else that uses the service."""

    hud: HudBridge
    bus: EventBus
    bridge: ServiceBridge
    client: DesktopClient
    sessions: sessionmaker[Session]
    #: Lines shown on screen, private ones included, and pages opened in the browser.
    toasts: list[str]
    opened: list[str]

    def said(self, text: str) -> bool:
        return any(text in toast for toast in self.toasts)


@pytest.fixture
def service_url(service_client: tuple[JarvisClient, sessionmaker[Session]]) -> Iterator[str]:
    """The app `service_client` prepared, on a real port: the event stream needs one."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, lifespan="off", log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not (server.started and server.servers) and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.fixture
def letters(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(MockConnector, "done", [])
    monkeypatch.setattr(MockConnector, "letters", [ResultItem(title="From Priya", detail=MARKER)])
    monkeypatch.setattr(Letters, "signed_in", False)
    with registry.registered(Letters):
        yield
    CONFIRM_TOKENS.clear()


@pytest.fixture
async def desk(
    make_stack: Callable[..., Stack],
    pump: Pump,
    service_url: str,
    service_client: tuple[JarvisClient, sessionmaker[Session]],
    letters: None,
    providers: None,  # noqa: F811
) -> AsyncIterator[Desk]:
    stack = make_stack(live=True)
    stack.mock.detach()  # live mode has no demo source
    toasts: list[str] = []
    opened: list[str] = []

    def open_url(url: str) -> bool:
        opened.append(url)
        return True

    stack.hud.noticeShown.connect(lambda text, _level: toasts.append(text))
    bridge = ServiceBridge(stack.bus, client_factory=lambda: DesktopClient(service_url, SERVICE_TOKEN),
                           ensure=lambda: service_url, open_url=open_url)
    client = DesktopClient(service_url, SERVICE_TOKEN)
    desk = Desk(stack.hud, stack.bus, bridge, client, service_client[1], toasts, opened)
    bridge.start()
    await online(desk, pump)
    yield desk
    await bridge.stop()
    client.close()
    assert stack.warnings == []


async def eventually(pump: Pump, check: Callable[[], bool]) -> None:
    await settle(pump, check, seconds=10)


async def online(desk: Desk, pump: Pump) -> None:
    await eventually(pump, lambda: desk.hud.property("serviceState") == "connected")


async def ask_to_send(desk: Desk, pump: Pump) -> dict[str, object]:
    """Tell the assistant to write to Priya; returns what the confirmation sheet shows."""
    scripted.SCRIPTS["primary"] = {"intent": "system.status", "reply": "", "entities": {"to": "Priya", "body": BODY}}
    accepted: list[AskAccepted] = []
    subscription = desk.bus.subscribe(AskAccepted, accepted.append)
    assert desk.hud.submit("Write to Priya about Friday")
    await eventually(pump, lambda: bool(accepted) and desk.hud.property("sheetVisible"))
    subscription.cancel()
    assert await asyncio.to_thread(wait_for_turn, accepted[0].reply_id)
    return desk.hud.property("approval")


async def read_to_the_end(desk: Desk, pump: Pump) -> None:
    def scrolled() -> bool:
        desk.hud.key(Qt.Key.Key_Down.value, 0, False)
        return desk.hud.property("approveBlocked") == ""

    await eventually(pump, scrolled)


def approve_again(desk: Desk, shown: dict[str, object]) -> None:
    """A late approval of a request that is already closed, past the HUD's own checks."""
    desk.bus.emit(ApprovalDecision(approval_id=str(shown["approvalId"]), execution_id=str(shown["executionId"]),
                                   decision="APPROVED", on_screen_only=True))


# --- the confirmation sheet ---------------------------------------------------------------------


async def test_a_send_shows_everything_and_runs_once_when_approved(desk: Desk, pump: Pump) -> None:
    shown = await ask_to_send(desk, pump)
    assert shown["title"] == "Send this letter?" and shown["onScreen"] is True
    assert shown["fields"] == [{"label": "To", "value": "priya@example.com"}]
    assert shown["body"] == BODY
    assert MockConnector.done == []

    await read_to_the_end(desk, pump)
    desk.hud.approve()
    desk.hud.approve()  # a double click
    await eventually(pump, lambda: desk.hud.property("pendingApprovals") == 0 and desk.said("Done, sir."))
    assert MockConnector.done == [SENT]

    approve_again(desk, shown)
    await eventually(pump, lambda: desk.said("already resolved"))
    assert MockConnector.done == [SENT]


async def test_a_rejected_send_never_runs(desk: Desk, pump: Pump) -> None:
    shown = await ask_to_send(desk, pump)
    desk.hud.reject()
    await eventually(pump, lambda: desk.hud.property("pendingApprovals") == 0)
    approve_again(desk, shown)
    await eventually(pump, lambda: desk.said("already resolved (REJECTED)"))
    assert MockConnector.done == []


async def test_an_expired_send_never_runs(desk: Desk, pump: Pump) -> None:
    shown = await ask_to_send(desk, pump)
    with desk.sessions() as db:
        db.query(ExecutionApprovalRequest).update({"expires_at": datetime.now(UTC) - timedelta(minutes=1)})
        db.commit()
        Jarvis(db).expire_approvals()  # the scheduler does this, unless the sheet's token request got there first
    await eventually(pump, lambda: desk.said("Request expired: Send this letter. Nothing was done."))
    assert desk.hud.property("sheetVisible") is False
    approve_again(desk, shown)
    await eventually(pump, lambda: desk.said("already resolved (EXPIRED)"))
    assert MockConnector.done == []


async def test_a_request_made_while_the_hud_was_away_is_shown_in_full(desk: Desk, pump: Pump) -> None:
    await desk.bridge.stop()
    desk.client.run_connector("mock_send", {"to": "Priya", "body": BODY})
    desk.bridge.start()
    await eventually(pump, lambda: desk.hud.property("sheetVisible"))
    shown = desk.hud.property("approval")
    assert shown["fields"] == [{"label": "To", "value": "priya@example.com"}] and shown["body"] == BODY
    assert shown["expires"].endswith(" IST") and desk.hud.property("sheetExpired") is False


# --- private results -------------------------------------------------------------------------------


async def replayed(client: JarvisClient) -> list[Event]:
    """Everything the service replays to a client that connects now."""
    end = Notice(text="end of the replay")
    assert domain_events.bus.emit_threadsafe(end)
    events: list[Event] = []
    async for event in client.events():
        if event == end:
            break
        events.append(event)
    return events


async def test_a_private_result_is_on_the_card_and_not_in_the_replay(desk: Desk, pump: Pump) -> None:
    kept = Notice(text="kept")
    assert domain_events.bus.emit_threadsafe(kept)
    desk.hud.openConnector("mock")
    desk.hud.runAction("mock_list")
    await eventually(pump, lambda: desk.hud.property("resultVisible"))
    card = desk.hud.property("result")
    assert card["private"] is True and card["rows"][0]["detail"] == MARKER

    history = await asyncio.wait_for(replayed(desk.client), 10)
    assert kept in history and MARKER not in repr(history)


# --- the Connectors panel and Settings --------------------------------------------------------------


async def test_connect_then_disconnect(desk: Desk, pump: Pump) -> None:
    desk.hud.openConnector("mock")

    def state() -> str:
        return desk.hud.property("connectorDetail")["connState"]

    assert state() == "disconnected" and desk.hud.property("connectorDetail")["needsSignIn"] is True
    desk.hud.toggleConnection()
    await eventually(pump, lambda: desk.hud.property("connectorDetail")["busy"] is False)
    assert desk.opened == [SIGN_IN_PAGE] and state() == "disconnected"

    Letters.signed_in = True
    Letters.announce()
    await eventually(pump, lambda: state() == "connected")
    desk.hud.toggleConnection()
    await eventually(pump, lambda: state() == "disconnected" and desk.said("Mock disconnected."))
    assert Letters.signed_in is False


async def test_activity_lists_what_was_done_newest_first(desk: Desk, pump: Pump) -> None:
    desk.client.run_connector("mock_note", {"text": "hello"})
    desk.hud.openConnector("mock")
    desk.hud.runAction("mock_list")
    await eventually(pump, lambda: len(desk.hud.property("connectorDetail")["activity"]) == 2)
    rows = desk.hud.property("connectorDetail")["activity"]
    assert [row["summary"] for row in rows] == ["List letters: done", "Write a note: done"]
    assert all(row["ok"] and row["kind"] == "action" and row["time"].startswith("Today") for row in rows)


def engine_sends_memories(desk: Desk) -> bool:
    with desk.sessions() as db:
        return memories_may_be_sent(db)


async def test_the_memory_switch_changes_what_the_engine_sends(desk: Desk, pump: Pump) -> None:
    await eventually(pump, lambda: desk.hud.property("memoriesLabel") == "On")  # never saved
    assert engine_sends_memories(desk) is True
    desk.hud.toggleMemories()
    await eventually(pump, lambda: desk.hud.property("memoriesLabel") == "Off")
    assert engine_sends_memories(desk) is False
    desk.hud.toggleMemories()
    await eventually(pump, lambda: desk.hud.property("memoriesLabel") == "On")
    assert engine_sends_memories(desk) is True


async def test_a_switch_turned_off_elsewhere_is_off_on_both_sides(desk: Desk, pump: Pump) -> None:
    await eventually(pump, lambda: desk.hud.property("memoriesLabel") == "On")
    desk.client.set_setting(AppSettingCreate(key="assistant.send_memories", value="off"))
    desk.hud.showPanel("settings")
    await eventually(pump, lambda: desk.hud.property("memoriesLabel") == "Off")
    assert engine_sends_memories(desk) is False
