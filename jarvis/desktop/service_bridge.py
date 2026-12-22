"""The desktop's link to the engine service.

Starts the service if needed (`ensure_service`), opens its event stream, seeds the HUD with
current jobs and pending approvals, then republishes the stream's typed events on the HUD's
local bus. The panels never know the network exists.

It also carries the HUD's decisions back: an `ApprovalDecision` from the confirmation
sheet becomes a REST call, with a ConfirmToken for on-screen-only approvals. The token
is minted when the sheet is shown (`ConfirmationShown`) and re-minted if it has aged.

It also carries the command box: an `AskRequested` becomes `client.ask(...)` with the
session's conversation id, and the reply streams back as `AssistantReply` events. The Usage
panel's summary is fetched when the panel opens and again (debounced) after `UsageRecorded`.

Connectors work the same way: the panel's requests (sign in, disconnect, recent activity, start
an action) and the "send memories" switch are local events answered here over REST. A sign-in
page is opened in the browser only if it is HTTPS.

Every HTTP call runs in a worker thread (`asyncio.to_thread`), never on the GUI thread.
Only engine-domain events are accepted from the network: input, UI and decision events
are local, so the service can never drive the HUD or approve anything by itself.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from pydantic import JsonValue

from jarvis.desktop.assistant import (
    AskAccepted,
    AskFailed,
    AskRequested,
    SERVICE_OFFLINE,
    NewConversation,
    UsageRequested,
    UsageSnapshot,
    plain,
)
from jarvis.desktop.connectors import (
    SEND_MEMORIES,
    ActivityLoaded,
    ActivityRequested,
    ConnectorDetails,
    ConnectorSettled,
    ConnectRequested,
    DisconnectRequested,
    MemorySwitchChange,
    MemorySwitchRequested,
    MemorySwitchState,
    PrivateNotice,
    RunActionRequested,
    switch_is_on,
)
from jarvis.engine.schemas.assistant import UsageSummary, UtteranceAccepted
from jarvis.engine.schemas.connector import (
    ConnectorActionResponse,
    ConnectorActivity,
    ConnectorInfo,
    ConnectorSignIn,
)
from jarvis.engine.schemas.execution import ApprovalRequestResponse, ExecutionResponse
from jarvis.engine.schemas.job import JobResponse
from jarvis.engine.schemas.setting import AppSettingCreate, AppSettingResponse
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    ApprovalDecision,
    ApprovalDecisionFailed,
    ApprovalRequested,
    ApprovalResolved,
    AssistantReply,
    ConfirmationShown,
    ConnectorResult,
    ConnectorState,
    ConnectorStatus,
    Event,
    ExecutionUpdated,
    JobUpdate,
    MemoryChanged,
    Notice,
    NoticeLevel,
    ScheduleFired,
    ServiceState,
    ServiceStatus,
    UiStateChanged,
    UsageRecorded,
    summarize_args,
)

log = logging.getLogger(__name__)

#: Event types the desktop accepts from the service.
ACCEPTED: tuple[type[Event], ...] = (
    JobUpdate,
    Notice,
    ConnectorStatus,
    ConnectorResult,
    ApprovalRequested,
    ApprovalResolved,
    ExecutionUpdated,
    MemoryChanged,
    ScheduleFired,
    AssistantReply,
    UsageRecorded,
)
#: Usage is fetched at most this often while UsageRecorded events keep coming.
USAGE_DEBOUNCE_SECONDS = 1.0
#: Jobs shown on connect (newest first).
SEED_JOBS = 20
#: Lines of recent activity in a connector's detail view.
ACTIVITY_LIMIT = 20
#: A minted ConfirmToken is used only while comfortably inside its two-minute life.
TOKEN_REUSE_SECONDS = 90.0
RETRY_SECONDS = (1.0, 2.0, 5.0, 10.0, 30.0)


class DesktopApi(Protocol):
    """What the bridge needs from `jarvis.client.DesktopClient` (tests pass a fake)."""

    def pending_approvals(self) -> list[ApprovalRequestResponse]: ...
    def list_jobs(self) -> list[JobResponse]: ...
    def mint_confirm_token(self, approval_id: str) -> str: ...
    def decide_confirmed(
        self, execution_id: str, approval_id: str, decision: str, confirm_token: str | None = None,
        feedback: str | None = None,
    ) -> ExecutionResponse: ...
    def events(
        self, after: str | None = None, *, reconnect: bool = True,
        on_open: Callable[[], Awaitable[None]] | None = None,
    ) -> AsyncIterator[Event]: ...
    def ask(self, text: str, conversation_id: str | None = None, source: str = "typed") -> UtteranceAccepted: ...
    def usage_summary(self) -> UsageSummary: ...
    def connectors(self) -> list[ConnectorInfo]: ...
    def connect(self, connector_id: str) -> ConnectorSignIn: ...
    def disconnect(self, connector_id: str) -> ConnectorInfo: ...
    def connector_activity(self, connector_id: str, limit: int = 20) -> list[ConnectorActivity]: ...
    def run_connector(
        self, name: str, args: dict[str, JsonValue], source: str = "rest",
    ) -> ConnectorActionResponse: ...
    def get_setting(self, key: str) -> AppSettingResponse: ...
    def set_setting(self, payload: AppSettingCreate) -> AppSettingResponse: ...
    def close(self) -> None: ...


def _default_client() -> DesktopApi:
    from jarvis.client import DesktopClient

    return DesktopClient()


def _default_ensure() -> str:
    from jarvis.client import ensure_service

    return ensure_service()


def _default_open_url(url: str) -> bool:
    from jarvis.desktop.ui.browser import open_https

    return open_https(url)


def _approval_event(approval: ApprovalRequestResponse) -> ApprovalRequested:
    """A pending approval row as the event that announced it, preview included."""
    preview = approval.preview or {}
    return ApprovalRequested(
        approval_id=approval.id,
        execution_id=approval.execution_id,
        request_type=approval.request_type,
        tool_name=approval.tool_name,
        node_key=approval.node_key,
        on_screen_only=approval.on_screen_only,
        summary=summarize_args(approval.tool_args),
        title=preview.get("title") or "",
        fields=preview.get("fields") or [],
        body=preview.get("body") or "",
        expires_at=approval.expires_at,
    )


def _details_event(connector: ConnectorInfo) -> ConnectorDetails:
    return ConnectorDetails(connector_id=connector.id, info={
        "description": connector.description,
        "hosts": connector.hosts,
        "opens": connector.opens,
        "actions": [{"name": action.name, "title": action.title, "effect": action.effect,
                     "input_schema": action.input_schema} for action in connector.actions],
    })


def _status_event(connector: ConnectorInfo) -> ConnectorStatus:
    return ConnectorStatus(
        connector_id=connector.id, name=connector.name, tier=connector.tier, state=ConnectorState(connector.state),
        detail=connector.detail, needs_sign_in=connector.needs_sign_in,
    )


def _detail(exc: BaseException) -> str:
    detail = getattr(exc, "detail", None)
    return str(detail or exc) or type(exc).__name__


class ServiceBridge:
    def __init__(
        self,
        bus: EventBus,
        client_factory: Callable[[], DesktopApi] = _default_client,
        ensure: Callable[[], str] = _default_ensure,
        retry: tuple[float, ...] = RETRY_SECONDS,
        usage_debounce: float = USAGE_DEBOUNCE_SECONDS,
        open_url: Callable[[str], bool] = _default_open_url,
    ) -> None:
        self._bus = bus
        self._client_factory = client_factory
        self._ensure = ensure
        self._retry = retry
        self._client: DesktopApi | None = None
        self._task: asyncio.Task[None] | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._cursor: str | None = None
        self._started = datetime.now(UTC)
        self._tokens: dict[str, tuple[str, float]] = {}
        self._state: ServiceState | None = None
        #: The session's conversation: every ask continues it until "new conversation".
        self._conversation_id: str | None = None
        self._usage_debounce = usage_debounce
        self._usage_task: asyncio.Task[None] | None = None
        self._usage_open = False
        self._open_url = open_url
        #: Reads and writes of the memory switch take turns, so an old read can't undo a new save.
        self._switch_lock = asyncio.Lock()
        bus.subscribe(ApprovalDecision, self._on_decision)
        bus.subscribe(ConfirmationShown, self._on_confirmation_shown)
        bus.subscribe(AskRequested, self._on_ask)
        bus.subscribe(NewConversation, self._on_new_conversation)
        bus.subscribe(UsageRequested, lambda _e: self._spawn(self._load_usage()))
        bus.subscribe(UiStateChanged, self._on_ui_state)
        bus.subscribe(UsageRecorded, self._on_usage_recorded)
        bus.subscribe(ConnectRequested, lambda e: self._spawn(self._connect(e.connector_id)))
        bus.subscribe(DisconnectRequested, lambda e: self._spawn(self._disconnect(e.connector_id)))
        bus.subscribe(ActivityRequested, lambda e: self._spawn(self._load_activity(e.connector_id)))
        bus.subscribe(RunActionRequested, lambda e: self._spawn(self._run_action(e)))
        bus.subscribe(MemorySwitchRequested, lambda _e: self._spawn(self._load_switch()))
        bus.subscribe(MemorySwitchChange, lambda e: self._spawn(self._save_switch(e.on)))

    @property
    def state(self) -> ServiceState | None:
        return self._state

    @property
    def conversation_id(self) -> str | None:
        return self._conversation_id

    # --- lifecycle --------------------------------------------------------------

    def start(self) -> None:
        self._started = datetime.now(UTC)
        self._task = asyncio.get_running_loop().create_task(self._run())

    async def stop(self) -> None:
        for task in [self._task, *self._tasks]:
            if task is not None:
                task.cancel()
        for task in [self._task, *self._tasks]:
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):  # noqa: BLE001  (shutting down)
                    pass
        if self._client is not None:
            await asyncio.to_thread(self._client.close)
            self._client = None

    def _status(self, state: ServiceState, detail: str = "") -> None:
        if state is not self._state:
            self._state = state
            self._bus.emit(ServiceStatus(state=state, detail=detail))

    async def _run(self) -> None:
        attempt = 0
        while True:
            self._status(ServiceState.CONNECTING if attempt == 0 else ServiceState.RECONNECTING)
            try:
                await asyncio.to_thread(self._ensure)
                if self._client is None:
                    self._client = await asyncio.to_thread(self._client_factory)
                await self._follow()
                # The stream ended without an error (the service is shutting down): reconnect.
                attempt = 1
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001  (the HUD must keep running offline)
                log.info("Engine service unavailable: %s", _detail(exc))
                if self._state is ServiceState.CONNECTED:
                    attempt = 0  # it was up until now, so the waits start over
                if attempt == 0:
                    self._say(f"Engine offline: {_detail(exc)}", NoticeLevel.WARNING)
                self._status(ServiceState.OFFLINE, _detail(exc))
                attempt += 1
            delay = self._retry[min(attempt, len(self._retry)) - 1] if self._retry else 1.0
            await asyncio.sleep(delay)

    async def _on_open(self) -> None:
        """The stream is up, so whatever happens from here arrives on it: fetch what was there before."""
        await self._seed()
        self._status(ServiceState.CONNECTED)
        if self._usage_open:
            self._spawn(self._load_usage())
        self._spawn(self._load_switch())

    async def _seed(self) -> None:
        """Pending approvals, recent jobs and connectors, so the HUD is right before any event arrives."""
        from jarvis.engine.domain_events import job_update

        client = self._client
        assert client is not None
        approvals = await asyncio.to_thread(client.pending_approvals)
        jobs = await asyncio.to_thread(client.list_jobs)
        for job in list(jobs)[:SEED_JOBS]:
            self._bus.emit(job_update(job))
        for approval in approvals:
            self._bus.emit(_approval_event(approval))
        await self._seed_connectors(client)

    async def _seed_connectors(self, client: DesktopApi) -> None:
        try:
            connectors = await asyncio.to_thread(client.connectors)
        except Exception as exc:  # noqa: BLE001  (approvals and jobs still work without them)
            log.warning("Connectors unavailable: %s", _detail(exc))
            return
        for connector in connectors:
            self._show_connector(connector)

    async def _follow(self) -> None:
        client = self._client
        assert client is not None
        async for event in client.events(after=self._cursor, reconnect=False, on_open=self._on_open):
            if event.replayable:  # the service can't resume after an event it didn't keep
                self._cursor = event.id
            if not isinstance(event, ACCEPTED):
                log.debug("Ignored %s from the service", type(event).__name__)
                continue
            if isinstance(event, Notice) and event.ts < self._started:
                continue  # replayed history: no toasts for what happened before the HUD started
            log.debug("From the service: %s", type(event).__name__)
            self._bus.emit(event)

    # --- decisions from the confirmation sheet ---------------------------------

    def _spawn(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _on_confirmation_shown(self, event: ConfirmationShown) -> None:
        self._spawn(self._mint(event.approval_id))

    async def _mint(self, approval_id: str) -> str | None:
        client = self._client
        if client is None:
            return None
        try:
            token = await asyncio.to_thread(client.mint_confirm_token, approval_id)
        except Exception as exc:  # noqa: BLE001
            self._say(f"Couldn't prepare the confirmation: {_detail(exc)}", NoticeLevel.WARNING)
            return None
        self._tokens[approval_id] = (token, time.monotonic())
        return token

    def _fresh_token(self, approval_id: str) -> str | None:
        token, minted = self._tokens.pop(approval_id, (None, 0.0))
        return token if token and time.monotonic() - minted < TOKEN_REUSE_SECONDS else None

    def _on_decision(self, event: ApprovalDecision) -> None:
        self._spawn(self._decide(event))

    async def _decide(self, event: ApprovalDecision) -> None:
        label = event.tool_name or "the action"
        client = self._client
        if client is None:
            self._say(f"Engine offline; {label} is still waiting.", NoticeLevel.WARNING)
            self._bus.emit(ApprovalDecisionFailed(approval_id=event.approval_id))
            return
        token = None
        if event.decision == "APPROVED" and event.on_screen_only:
            token = self._fresh_token(event.approval_id) or await self._mint(event.approval_id)
            if token is None:
                self._bus.emit(ApprovalDecisionFailed(approval_id=event.approval_id))
                return
        try:
            await asyncio.to_thread(
                client.decide_confirmed, event.execution_id, event.approval_id, event.decision, token
            )
        except Exception as exc:  # noqa: BLE001
            self._say(f"Couldn't send the decision: {_detail(exc)}", NoticeLevel.ERROR)
            self._bus.emit(ApprovalDecisionFailed(approval_id=event.approval_id))
            return
        self._tokens.pop(event.approval_id, None)
        self._bus.emit(ApprovalResolved(approval_id=event.approval_id, execution_id=event.execution_id,
                                        decision=event.decision))
        verb = "Approved" if event.decision == "APPROVED" else "Rejected"
        self._say(f"{verb}: {label}.", NoticeLevel.SUCCESS if verb == "Approved" else NoticeLevel.INFO)

    # --- the command box --------------------------------------------------------------

    def _on_ask(self, event: AskRequested) -> None:
        self._spawn(self._ask(event))

    async def _ask(self, event: AskRequested) -> None:
        client = self._client
        if client is None or self._state is not ServiceState.CONNECTED:
            self._bus.emit(AskFailed(ask_id=event.ask_id, detail=SERVICE_OFFLINE))
            return
        try:
            accepted = plain(await asyncio.to_thread(client.ask, event.text, self._conversation_id, event.source))
        except Exception as exc:  # noqa: BLE001
            self._bus.emit(AskFailed(ask_id=event.ask_id, detail=_detail(exc)))
            return
        self._conversation_id = str(accepted["conversation_id"])
        self._bus.emit(AskAccepted(ask_id=event.ask_id, conversation_id=self._conversation_id,
                                   reply_id=str(accepted["reply_id"])))

    def _on_new_conversation(self, _event: NewConversation) -> None:
        self._conversation_id = None

    # --- the Usage panel -----------------------------------------------------------------

    def _on_ui_state(self, event: UiStateChanged) -> None:
        # The HUD asks for a summary when the panel opens (UsageRequested); this only tracks
        # whether it is open, so UsageRecorded refreshes it while someone is looking.
        self._usage_open = event.expanded and event.panel == "usage"

    def _on_usage_recorded(self, _event: UsageRecorded) -> None:
        if self._usage_open and (self._usage_task is None or self._usage_task.done()):
            self._usage_task = asyncio.get_running_loop().create_task(self._load_usage(self._usage_debounce))
            self._tasks.add(self._usage_task)
            self._usage_task.add_done_callback(self._tasks.discard)

    async def _load_usage(self, delay: float = 0.0) -> None:
        if delay:
            await asyncio.sleep(delay)  # later UsageRecorded events fold into this one fetch
        client = self._client
        if client is None:
            return
        try:
            summary = plain(await asyncio.to_thread(client.usage_summary))
        except Exception as exc:  # noqa: BLE001
            log.info("Usage summary unavailable: %s", _detail(exc))
            return
        self._bus.emit(UsageSnapshot(summary=summary))

    # --- connectors ----------------------------------------------------------------------

    def _show_connector(self, connector: ConnectorInfo) -> None:
        self._bus.emit(_details_event(connector))
        self._bus.emit(_status_event(connector))

    async def _connect(self, connector_id: str) -> None:
        """Fetch the sign-in page and open it; a ConnectorStatus event follows once it completes."""
        try:
            if (client := self._online("nothing was connected")) is None:
                return
            page = await asyncio.to_thread(client.connect, connector_id)
            if self._open_url(page.url):
                self._say("Finish signing in in your browser.")
            else:
                self._say("Couldn't open the sign-in page: it isn't a secure address, or no browser opened.",
                          NoticeLevel.ERROR)
        except Exception as exc:  # noqa: BLE001
            self._say(f"Couldn't start the sign-in: {_detail(exc)}", NoticeLevel.WARNING)
        finally:
            self._bus.emit(ConnectorSettled(connector_id=connector_id))

    async def _disconnect(self, connector_id: str) -> None:
        try:
            if (client := self._online("nothing was disconnected")) is None:
                return
            connector = await asyncio.to_thread(client.disconnect, connector_id)
            self._show_connector(connector)
            self._say(f"{connector.name} disconnected.", NoticeLevel.SUCCESS)
        except Exception as exc:  # noqa: BLE001
            self._say(f"Couldn't disconnect: {_detail(exc)}", NoticeLevel.ERROR)
        finally:
            self._bus.emit(ConnectorSettled(connector_id=connector_id))

    async def _load_activity(self, connector_id: str) -> None:
        client = self._client
        if client is None or self._state is not ServiceState.CONNECTED:
            self._bus.emit(ActivityLoaded(connector_id=connector_id, error=SERVICE_OFFLINE))
            return
        try:
            rows = await asyncio.to_thread(client.connector_activity, connector_id, ACTIVITY_LIMIT)
        except Exception as exc:  # noqa: BLE001
            self._bus.emit(ActivityLoaded(connector_id=connector_id, error=_detail(exc)))
            return
        self._bus.emit(ActivityLoaded(connector_id=connector_id, rows=[
            {"at": row.at, "kind": row.kind, "summary": row.summary, "ok": row.ok} for row in rows]))

    async def _run_action(self, event: RunActionRequested) -> None:
        """Start an action from the panel. Its result card and any confirmation arrive as events."""
        client = self._online("nothing was done")
        if client is None:
            return
        try:
            done = await asyncio.to_thread(client.run_connector, event.name, event.args, "desktop")
        except Exception as exc:  # noqa: BLE001
            self._say(f"That didn't work: {_detail(exc)}", NoticeLevel.ERROR)
            return
        if done.status != "waiting":  # the confirmation sheet takes a waiting one from here
            self._say_outcome(done)

    def _say_outcome(self, done: ConnectorActionResponse) -> None:
        ok = done.status == "done"
        text = done.text
        if not text and not ok:
            text = done.error or "That didn't work."
        if not text:
            return
        if done.private:
            self._bus.emit(PrivateNotice(text=text, ok=ok))
        else:
            self._say(text, NoticeLevel.SUCCESS if ok else NoticeLevel.ERROR)

    # --- the "send memories" switch --------------------------------------------------------

    async def _read_switch(self, client: DesktopApi) -> bool | None:
        try:
            row = await asyncio.to_thread(client.get_setting, SEND_MEMORIES)
        except Exception as exc:  # noqa: BLE001
            if getattr(exc, "status_code", None) == 404:
                return True  # never saved: the engine's default
            log.info("Setting unavailable: %s", _detail(exc))
            return None
        return switch_is_on(row.value)

    async def _load_switch(self) -> None:
        client = self._client
        if client is None or self._state is not ServiceState.CONNECTED:
            return
        async with self._switch_lock:
            self._bus.emit(MemorySwitchState(on=await self._read_switch(client)))

    async def _save_switch(self, on: bool) -> None:
        client = self._online("the setting is unchanged")
        if client is None:
            self._bus.emit(MemorySwitchState(on=None))
            return
        async with self._switch_lock:
            try:
                row = await asyncio.to_thread(client.set_setting, AppSettingCreate(
                    key=SEND_MEMORIES, value="true" if on else "false", category="assistant", data_type="boolean",
                    description="Send saved memories to the cloud model with each question.",
                ))
                saved: bool | None = switch_is_on(row.value)
            except Exception as exc:  # noqa: BLE001
                self._say(f"Setting not saved: {_detail(exc)}", NoticeLevel.ERROR)
                # A timed-out save may have gone through, so show what the engine holds now.
                saved = await self._read_switch(client)
            self._bus.emit(MemorySwitchState(on=saved))

    def _online(self, otherwise: str) -> DesktopApi | None:
        """The client, or None after saying that the engine is offline."""
        if self._client is not None and self._state is ServiceState.CONNECTED:
            return self._client
        self._say(f"Engine offline; {otherwise}.", NoticeLevel.WARNING)
        return None

    def _say(self, text: str, level: NoticeLevel = NoticeLevel.INFO) -> None:
        self._bus.emit(Notice(text=text, level=level))
