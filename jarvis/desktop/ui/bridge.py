"""The HUD facade QML talks to: bus events in, Qt properties and signals out.

QML never touches the bus directly. Keys and clicks come in through slots and
go onto the bus as the same events gestures and voice will produce; state the
HUD shows comes back from the bus into the properties below.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import datetime
from typing import Protocol

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from jarvis.desktop.assistant import (
    SERVICE_OFFLINE,
    SHOW_PANEL_INTENT,
    AskAccepted,
    AskFailed,
    AskRequested,
    NewConversation,
    Reply,
    ReplyAssembler,
    UsageRequested,
    UsageSnapshot,
    panel_from_outcome,
    plain,
)
from jarvis.desktop.config.settings import SettingsStore, UiSettings
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    PANELS,
    ApprovalDecision,
    ApprovalDecisionFailed,
    ApprovalRequested,
    ApprovalResolved,
    AssistantReply,
    AudioLevel,
    CameraState,
    CameraStatus,
    Command,
    CommandEvent,
    ConnectorState,
    ConnectorStatus,
    InputEvent,
    InputKind,
    InputSource,
    JobState,
    JobUpdate,
    ConfirmationShown,
    Notice,
    NoticeLevel,
    ServiceState,
    ServiceStatus,
    UiStateChanged,
    UsageRecorded,
)
from jarvis.desktop.input.keyboard import KEY_HELP, map_key
from jarvis.desktop.voice.events import MIC_OPEN, VoiceLevel, VoiceState, VoiceStatus, VoiceTranscript
from jarvis.desktop.ui.models import KeyedListModel
from jarvis.desktop.ui.state import HudState, reduce
from jarvis.desktop.ui.theme import ThemeController

log = logging.getLogger(__name__)

WAVE_BARS = 64
PANEL_TITLES = {"home": "Home", "jobs": "Jobs", "connectors": "Connectors", "settings": "Settings", "usage": "Usage"}
#: Exchanges (question and reply) kept in the scrollable reply list.
EXCHANGE_LIMIT = 8
#: Listening (after a wake) ends on its own after this long if nothing is asked.
LISTEN_TIMEOUT_MS = 8000
#: While voice levels arrive, the waveform ignores the level meter for this long.
VOICE_LEVEL_HOLD_S = 0.3
#: How the HUD names each voice state (Settings panel and the header chip).
VOICE_LABELS: dict[VoiceState, str] = {
    VoiceState.OFF: "Off",
    VoiceState.STARTING: "Starting",
    VoiceState.LISTENING: "Listening for \"hey Jarvis\"",
    VoiceState.RECORDING: "Recording",
    VoiceState.TRANSCRIBING: "Transcribing",
    VoiceState.MODELS_MISSING: "Models missing",
    VoiceState.NO_MIC: "No microphone",
    VoiceState.ERROR: "Stopped (error)",
}
#: How the header shows the link to the engine service: label and tone (see Tones.js).
SERVICE_CHIPS: dict[ServiceState, tuple[str, str]] = {
    ServiceState.DEMO: ("DEMO", "dim"),
    ServiceState.CONNECTING: ("CONNECTING", "accent"),
    ServiceState.CONNECTED: ("ONLINE", "success"),
    ServiceState.RECONNECTING: ("RECONNECTING", "warning"),
    ServiceState.OFFLINE: ("OFFLINE", "danger"),
}
#: Input kinds the confirmation sheet takes over while it is open.
_SHEET_FOCUS_KINDS = (InputKind.FOCUS_NEXT, InputKind.FOCUS_PREV, InputKind.NEXT_PANEL, InputKind.PREV_PANEL)


class AudioControl(Protocol):
    def set_source(self, source: str) -> str: ...


class GestureControl(Protocol):
    def set_enabled(self, enabled: bool) -> bool: ...


class VoiceControl(Protocol):
    def set_enabled(self, enabled: bool) -> bool: ...


class SpeechOutput(Protocol):
    """Jarvis's voice (jarvis.desktop.voice.speech_control.SpeechControl)."""

    @property
    def speaking(self) -> bool: ...

    def say(self, text: str) -> None: ...

    def stream(self, key: str, text: str, final: bool) -> None: ...

    def stop(self) -> None: ...


def format_when(when: datetime | None) -> str:
    return when.astimezone().strftime("%a %H:%M") if when else ""


def usage_view(summary: dict[str, object] | None) -> dict[str, object]:
    """A UsageSummary (as a dict) in the shape the Usage panel binds to; None means not loaded yet."""
    s = summary or {}
    cap = s.get("cap_inr")
    month = float(s.get("month_inr") or 0.0)
    providers = []
    for item in s.get("by_provider") or []:  # type: ignore[union-attr]
        p = plain(item)
        providers.append({
            "provider": str(p.get("provider", "")),
            "model": str(p.get("model", "")),
            "calls": int(p.get("calls") or 0),
            "tokens": int(p.get("input_tokens") or 0) + int(p.get("output_tokens") or 0),
            "costInr": float(p.get("cost_inr") or 0.0),
            "fallbacks": int(p.get("fallbacks") or 0),
        })
    has_cap = cap is not None and float(cap) > 0  # type: ignore[arg-type]
    return {
        "loaded": summary is not None,
        "todayInr": float(s.get("today_inr") or 0.0),
        "monthInr": month,
        "todayCalls": int(s.get("today_calls") or 0),
        "monthCalls": int(s.get("month_calls") or 0),
        "providers": providers,
        "hasCap": has_cap,
        "capInr": float(cap) if has_cap else 0.0,  # type: ignore[arg-type]
        "capFraction": min(1.0, month / float(cap)) if has_cap else 0.0,  # type: ignore[arg-type]
        "capReached": bool(s.get("cap_reached")),
    }


class HudBridge(QObject):
    expandedChanged = Signal()
    stateChanged = Signal()
    zoomChanged = Signal()
    levelsChanged = Signal()
    micLiveChanged = Signal()
    cameraChanged = Signal()
    voiceChanged = Signal()
    settingsChanged = Signal()
    statsChanged = Signal()
    fpsChanged = Signal()
    serviceChanged = Signal()
    approvalsChanged = Signal()
    sheetChanged = Signal()
    commandBoxChanged = Signal()
    commandBoxOpened = Signal(str)
    repliesChanged = Signal()
    usageChanged = Signal()

    noticeShown = Signal(str, str)
    selectRequested = Signal()
    focusStep = Signal(int)
    moveRequested = Signal(float, float)
    collapseDone = Signal()
    quitRequested = Signal()

    def __init__(
        self,
        bus: EventBus,
        theme: ThemeController,
        settings: UiSettings,
        store: SettingsStore,
        audio: AudioControl | None = None,
        parent: QObject | None = None,
        live: bool = False,
        gestures: GestureControl | None = None,
        voice: VoiceControl | None = None,
        speech: SpeechOutput | None = None,
    ) -> None:
        super().__init__(parent)
        self._bus = bus
        self._theme = theme
        self._settings = settings
        self._store = store
        self._audio = audio
        self._state = HudState()
        self._levels = [0.0] * WAVE_BARS
        self._level = 0.0
        self._mic_live = False
        self._gestures = gestures
        self._camera = CameraState.OFF
        self._voice = voice
        self._voice_state = VoiceState.OFF
        self._speech = speech
        self._voice_level_until = 0.0
        self._spoken_asks: set[str] = set()  # replies being spoken as they stream
        self._fps = 0.0
        self._running = 0
        self._connected = 0
        self._connector_states: dict[str, str] = {}
        self._job_states: dict[str, str] = {}
        # Engine service link (live mode) and the confirmation sheet.
        self._live = live
        self._service = ServiceState.CONNECTING if live else ServiceState.DEMO
        self._service_detail = ""
        self._approvals: dict[str, dict[str, object]] = {}
        self._sheet_id: str | None = None
        self._sheet_deferred = False
        self._sheet_focus = "approve"
        self._sheet_busy = False
        self._sheet_shown: str | None = None  # the approval the open sheet is displaying
        # The command box, the replies it brings back, and the Usage panel.
        self._box_open = False
        self._box_seed = ""
        self._box_error = ""
        self._assembler = ReplyAssembler()
        self._ask_for_reply: dict[str, str] = {}  # reply_id -> ask_id
        self._waiting: set[str] = set()  # ask ids whose reply hasn't finished
        self._completed: set[str] = set()
        self._last_reply = ""
        self._usage: dict[str, object] = usage_view(None)

        self.jobs = KeyedListModel(
            ["jobId", "title", "jobState", "progress", "detail", "when"], "jobId", newest_first=True, limit=50,
            parent=self,
        )
        self.connectors = KeyedListModel(["connectorId", "name", "tier", "connState", "detail"], "connectorId",
                                         parent=self)
        self.notices = KeyedListModel(["noticeId", "text", "level", "time"], "noticeId", newest_first=True,
                                      limit=30, parent=self)
        self.exchanges = KeyedListModel(
            ["exchangeId", "prompt", "text", "done", "fallback", "error", "outcome"], "exchangeId",
            limit=EXCHANGE_LIMIT, parent=self,
        )

        self._listen_timer = QTimer(self)
        self._listen_timer.setSingleShot(True)
        self._listen_timer.setInterval(LISTEN_TIMEOUT_MS)
        self._listen_timer.timeout.connect(self._listen_timed_out)

        bus.subscribe(InputEvent, self._on_input)
        bus.subscribe(CommandEvent, self._on_command)
        bus.subscribe(JobUpdate, self._on_job)
        bus.subscribe(ConnectorStatus, self._on_connector)
        bus.subscribe(Notice, self._on_notice)
        bus.subscribe(AudioLevel, self._on_level)
        bus.subscribe(CameraStatus, self._on_camera)
        bus.subscribe(VoiceStatus, self._on_voice_status)
        bus.subscribe(VoiceLevel, self._on_voice_level)
        bus.subscribe(VoiceTranscript, self._on_transcript)
        bus.subscribe(ServiceStatus, self._on_service)
        bus.subscribe(ApprovalRequested, self._on_approval_requested)
        bus.subscribe(ApprovalResolved, self._on_approval_resolved)
        bus.subscribe(ApprovalDecisionFailed, self._on_decision_failed)
        bus.subscribe(AskAccepted, self._on_ask_accepted)
        bus.subscribe(AskFailed, self._on_ask_failed)
        bus.subscribe(AssistantReply, self._on_reply)
        bus.subscribe(UsageSnapshot, self._on_usage_snapshot)
        bus.subscribe(UsageRecorded, self._on_usage_recorded)
        theme.loadFailed.connect(lambda reason: self._say(f"Theme not applied: {reason}", NoticeLevel.WARNING))

    # --- state --------------------------------------------------------------

    @property
    def state(self) -> HudState:
        return self._state

    @property
    def settings(self) -> UiSettings:
        return self._settings

    def _set_state(self, new: HudState) -> None:
        old = self._state
        if new == old:
            return
        self._state = new
        if new.listening:
            self._listen_timer.start()
        else:
            self._listen_timer.stop()
        if new.expanded != old.expanded:
            self.expandedChanged.emit()
        if new.zoom != old.zoom:
            self.zoomChanged.emit()
        self.stateChanged.emit()
        self._bus.emit(UiStateChanged(expanded=new.expanded, listening=new.listening, panel=new.panel, zoom=new.zoom))
        if new.expanded and new.panel == "usage" and not (old.expanded and old.panel == "usage"):
            self._bus.emit(UsageRequested())

    def _listen_timed_out(self) -> None:
        self._set_state(replace(self._state, listening=False))

    # --- bus handlers -------------------------------------------------------

    def _on_input(self, event: InputEvent) -> None:
        if self._sheet_takes(event):
            return
        if event.kind in (InputKind.WAKE, InputKind.DISMISS) and self._speech is not None and self._speech.speaking:
            self._speech.stop()  # barge-in: a wake word, the palm or Esc stops Jarvis talking
            if event.kind is InputKind.DISMISS:
                return  # Esc only silenced him; the next one collapses
        if self._box_open and event.kind is InputKind.DISMISS:
            self.closeCommandBox()
            return
        new, effect = reduce(self._state, event)
        self._set_state(new)
        if effect.select:
            self.selectRequested.emit()
        if effect.focus:
            self.focusStep.emit(effect.focus)
        if effect.move is not None:
            self.moveRequested.emit(*effect.move)

    def _on_command(self, event: CommandEvent) -> None:
        s = self._settings
        match event.command:
            case Command.TOGGLE_PIN:
                s.always_on_top = not s.always_on_top
                self._say("Pinned on top." if s.always_on_top else "Unpinned.")
            case Command.TOGGLE_FPS:
                s.show_fps = not s.show_fps
            case Command.TOGGLE_OPAQUE:
                s.opaque = not s.opaque
                self._say("Opaque panel." if s.opaque else "Glass panel.")
            case Command.TOGGLE_MIC:
                if self._voice_on():
                    # M is the hard microphone switch: it stops voice too.
                    self._stop_voice()
                    s.audio_source = self._audio.set_source("fake") if self._audio else "fake"
                    self._say("Microphone off. Voice stopped.")
                    self._store.save(s)
                    self.settingsChanged.emit()
                    return
                wanted = "fake" if s.audio_source == "mic" else "mic"
                s.audio_source = self._audio.set_source(wanted) if self._audio else "fake"
                if s.audio_source == "mic":
                    self._say("Microphone on. Level only; nothing is recorded.")
                elif wanted == "fake":
                    self._say("Microphone off.")
            case Command.TOGGLE_CAMERA:
                if self._gestures is None:
                    self._say("Gestures aren't available here (demo or benchmark mode).")
                    return
                # Follow what the camera is doing, not the saved flag: after "no camera", G retries.
                wanted = self._camera not in (CameraState.STARTING, CameraState.LIVE)
                s.gestures_enabled = self._gestures.set_enabled(wanted)
                if not wanted:
                    self._say("Gesture camera off.")
                elif s.gestures_enabled:
                    self._say("Gesture camera on. Frames stay on this machine; open palm wakes me.")
            case Command.TOGGLE_VOICE:
                if self._voice is None:
                    self._say("Voice isn't available here (benchmark or tool mode).")
                    return
                if self._voice_on() or self._voice_state is VoiceState.STARTING:
                    self._stop_voice()
                    self._say("Voice off.")
                else:
                    s.voice_enabled = self._voice.set_enabled(True)
            case Command.CYCLE_THEME:
                self._theme.cycle()
                s.theme = self._theme.theme_id
                self._say(f"Theme: {self._theme.theme.name}.")
            case Command.QUIT:
                self.quitRequested.emit()
                return
            case Command.OPEN_COMMAND_BOX:
                self.openCommandBox("")
                return
            case _:
                return
        self._store.save(s)
        self.settingsChanged.emit()

    def _on_job(self, event: JobUpdate) -> None:
        self.jobs.upsert({
            "jobId": event.job_id,
            "title": event.title,
            "jobState": event.state.value,
            "progress": event.progress,
            "detail": event.detail,
            "when": format_when(event.next_run),
        })
        self._job_states[event.job_id] = event.state.value
        running = sum(1 for st in self._job_states.values() if st in (JobState.RUNNING, JobState.QUEUED))
        if running != self._running:
            self._running = running
            self.statsChanged.emit()

    def _on_connector(self, event: ConnectorStatus) -> None:
        self.connectors.upsert({
            "connectorId": event.connector_id,
            "name": event.name,
            "tier": event.tier,
            "connState": event.state.value,
            "detail": event.detail,
        })
        self._connector_states[event.connector_id] = event.state.value
        self._connected = sum(1 for st in self._connector_states.values() if st == ConnectorState.CONNECTED)
        self.statsChanged.emit()

    def _on_notice(self, event: Notice) -> None:
        self.notices.upsert({
            "noticeId": event.id,
            "text": event.text,
            "level": event.level.value,
            "time": event.ts.astimezone().strftime("%H:%M"),
        })
        self.noticeShown.emit(event.text, event.level.value)

    def _on_level(self, event: AudioLevel) -> None:
        if time.monotonic() < self._voice_level_until:
            return  # the waveform is following the voice (recording or speaking)
        self._push_level(event.level)
        if event.live != self._mic_live:
            self._mic_live = event.live
            self.micLiveChanged.emit()

    def _push_level(self, level: float) -> None:
        self._levels.pop(0)
        self._levels.append(level)
        self._level = level
        self.levelsChanged.emit()

    # --- voice ----------------------------------------------------------------------

    def _voice_on(self) -> bool:
        return self._voice_state in MIC_OPEN or self._voice_state is VoiceState.STARTING

    def _stop_voice(self) -> None:
        if self._voice is not None:
            self._voice.set_enabled(False)
        self._settings.voice_enabled = False
        if self._speech is not None:
            self._speech.stop()

    def _on_voice_status(self, event: VoiceStatus) -> None:
        if event.state is self._voice_state:
            return
        was_mic = self._voice_state in MIC_OPEN
        was_recording = self._voice_state in (VoiceState.RECORDING, VoiceState.TRANSCRIBING)
        self._voice_state = event.state
        if event.state not in MIC_OPEN and event.state is not VoiceState.STARTING:
            # A problem or a stop: voice is off until asked again (models missing, no mic, ...).
            if event.state is not VoiceState.OFF and self._settings.voice_enabled:
                self._settings.voice_enabled = False
                self._store.save(self._settings)
        self.voiceChanged.emit()
        self.settingsChanged.emit()
        recording = event.state in (VoiceState.RECORDING, VoiceState.TRANSCRIBING)
        if was_mic != (event.state in MIC_OPEN) or was_recording != recording:
            self.micLiveChanged.emit()

    def _on_voice_level(self, event: VoiceLevel) -> None:
        if event.kind == "mic" and self._voice_state is not VoiceState.RECORDING:
            return
        self._voice_level_until = time.monotonic() + VOICE_LEVEL_HOLD_S
        self._push_level(event.level)

    def _on_transcript(self, event: VoiceTranscript) -> None:
        """What was said after the wake word goes to the assistant exactly like typed text."""
        if not self._box_open:
            self.openCommandBox("")
        self._submit(event.text, source="voice")

    def _speaking_allowed(self) -> bool:
        return self._speech is not None and self._settings.speak_replies and self._voice_on()

    def _on_camera(self, event: CameraStatus) -> None:
        if event.state is not self._camera:
            was_live = self._camera is CameraState.LIVE
            self._camera = event.state
            self.cameraChanged.emit()
            if was_live != (event.state is CameraState.LIVE):
                self.micLiveChanged.emit()  # the orb's privacy ring covers both

    def _say(self, text: str, level: NoticeLevel = NoticeLevel.INFO) -> None:
        self._bus.emit(Notice(text=text, level=level))

    # --- engine service and approvals ---------------------------------------------

    def _on_service(self, event: ServiceStatus) -> None:
        if (event.state, event.detail) != (self._service, self._service_detail):
            self._service, self._service_detail = event.state, event.detail
            self.serviceChanged.emit()

    def _on_approval_requested(self, event: ApprovalRequested) -> None:
        if event.approval_id in self._approvals:
            return
        label = event.tool_name or (f"step {event.node_key}" if event.node_key else "an action")
        self._approvals[event.approval_id] = {
            "approvalId": event.approval_id,
            "executionId": event.execution_id,
            "tool": event.tool_name or "",
            "label": label,
            "summary": event.summary,
            "requestType": event.request_type,
            "onScreen": event.on_screen_only,
        }
        self.approvalsChanged.emit()
        self._sheet_deferred = False
        if not self._state.expanded:
            self._set_state(replace(self._state, expanded=True))
        self._say(f"Approval needed: {label}.", NoticeLevel.WARNING)
        self._refresh_sheet()

    def _on_approval_resolved(self, event: ApprovalResolved) -> None:
        if self._approvals.pop(event.approval_id, None) is None:
            return
        if self._sheet_id == event.approval_id:
            self._sheet_id = None
        self.approvalsChanged.emit()
        self._refresh_sheet()

    def _on_decision_failed(self, event: ApprovalDecisionFailed) -> None:
        if self._sheet_id == event.approval_id and self._sheet_busy:
            self._sheet_busy = False
            self.sheetChanged.emit()

    def _sheet_open(self) -> bool:
        return self._sheet_id is not None and not self._sheet_deferred

    def _refresh_sheet(self) -> None:
        """Show the oldest pending approval; mint its ConfirmToken if it needs on-screen confirmation."""
        was_id = self._sheet_id
        if self._sheet_id not in self._approvals:
            self._sheet_id = next(iter(self._approvals), None)
        row = self._approvals.get(self._sheet_id or "")
        if self._sheet_id != was_id:
            self._sheet_busy = False
            # Spending, messaging or irreversible: a stray Enter must not approve it.
            self._sheet_focus = "reject" if row and row["onScreen"] else "approve"
        shown = self._sheet_id if self._sheet_open() else None
        if shown and self._box_open:
            self.closeCommandBox()  # Enter must decide the sheet, not send a half-typed question
        if shown != self._sheet_shown and row and row["onScreen"] and shown:
            self._bus.emit(ConfirmationShown(approval_id=str(row["approvalId"])))
        self._sheet_shown = shown
        self.sheetChanged.emit()

    def _sheet_takes(self, event: InputEvent) -> bool:
        """While the sheet is open: SELECT decides, DISMISS closes it, focus keys switch buttons."""
        if not (self._sheet_open() and self._state.expanded):
            return False
        if event.kind is InputKind.SELECT:
            self._decide("APPROVED" if self._sheet_focus == "approve" else "REJECTED")
        elif event.kind is InputKind.DISMISS:
            self.dismissSheet()
        elif event.kind in _SHEET_FOCUS_KINDS:
            self._sheet_focus = "reject" if self._sheet_focus == "approve" else "approve"
            self.sheetChanged.emit()
        else:
            return False
        return True

    def _decide(self, decision: str) -> None:
        row = self._approvals.get(self._sheet_id or "")
        if row is None or self._sheet_busy:
            return
        self._sheet_busy = True
        self.sheetChanged.emit()
        self._bus.emit(ApprovalDecision(
            approval_id=str(row["approvalId"]),
            execution_id=str(row["executionId"]),
            decision=decision,  # type: ignore[arg-type]
            on_screen_only=bool(row["onScreen"]),
            tool_name=str(row["tool"]) or None,
        ))

    # --- the assistant: command box, replies and usage ---------------------------

    def _on_ask_accepted(self, event: AskAccepted) -> None:
        if self.exchanges.find(event.ask_id) is None:
            return  # asked by another HUD session or after "new conversation"
        self._ask_for_reply[event.reply_id] = event.ask_id
        reply = self._assembler.get(event.reply_id)
        if reply is not None:  # the stream beat the REST answer
            self._show_reply(event.ask_id, reply)

    def _on_ask_failed(self, event: AskFailed) -> None:
        row = self.exchanges.find(event.ask_id)
        if row is None:
            return
        self.exchanges.upsert({"exchangeId": event.ask_id, "done": True, "error": event.detail})
        self._waiting.discard(event.ask_id)
        self.repliesChanged.emit()
        # Give the question back so it can be sent again.
        self._box_error = event.detail if event.detail == SERVICE_OFFLINE else f"Not sent: {event.detail}"
        self.openCommandBox(str(row["prompt"]), keep_error=True)

    def _on_reply(self, event: AssistantReply) -> None:
        reply, _finished = self._assembler.add(event)
        ask_id = self._ask_for_reply.get(event.reply_id)
        if ask_id is not None:
            self._show_reply(ask_id, reply)

    def _show_reply(self, ask_id: str, reply: Reply) -> None:
        if ask_id not in self._completed and reply.text and not reply.error and self._speaking_allowed():
            self._spoken_asks.add(ask_id)
            self._speech.stream(ask_id, reply.text, reply.done)  # type: ignore[union-attr]
        self.exchanges.upsert({
            "exchangeId": ask_id,
            "text": reply.text,
            "done": reply.done,
            "fallback": reply.fallback,
            "error": reply.error,
            "outcome": reply.outcome,
        })
        if reply.done:
            self._waiting.discard(ask_id)
            self._last_reply = reply.text or reply.error
        self.repliesChanged.emit()
        if reply.done and ask_id not in self._completed:
            self._completed.add(ask_id)
            self._reply_finished(reply, streamed=ask_id in self._spoken_asks)
            self._spoken_asks.discard(ask_id)

    def _reply_finished(self, reply: Reply, streamed: bool = False) -> None:
        if reply.intent == SHOW_PANEL_INTENT:
            # The engine names the panel in `panel`; older replies only put it in `outcome`.
            named = getattr(reply.final, "panel", None) if reply.final is not None else None
            panel = named if named in PANELS else panel_from_outcome(reply.outcome)
            if panel is not None:
                self._bus.emit(InputEvent(kind=InputKind.SHOW_PANEL, source=InputSource.KEYBOARD, target=panel))
        if reply.text and not reply.error and not streamed:
            self.speak(reply.text)

    def speak(self, text: str) -> None:
        """Speak a whole text (replies already spoken while streaming don't come here).

        Only while voice is on and `speak_replies` is set; otherwise replies stay on screen.
        """
        if self._speaking_allowed():
            self._speech.say(text)  # type: ignore[union-attr]

    def _on_usage_snapshot(self, event: UsageSnapshot) -> None:
        self._usage = usage_view(event.summary)
        self.usageChanged.emit()

    def _on_usage_recorded(self, event: UsageRecorded) -> None:
        if event.cap_reached and not self._usage["capReached"]:
            self._usage = {**self._usage, "capReached": True}
            self.usageChanged.emit()

    def set_fps(self, fps: float) -> None:
        if abs(fps - self._fps) >= 0.5:
            self._fps = fps
            self.fpsChanged.emit()

    # --- slots for QML ------------------------------------------------------

    @Slot(int, int, bool, result=bool)
    def key(self, key: int, modifiers: int, auto_repeat: bool) -> bool:
        event = map_key(key, modifiers, auto_repeat)
        if event is None:
            return False
        self._bus.emit(event)
        return True

    @Slot(str)
    def pointer(self, kind: str) -> None:
        """A click or tap that stands for an input kind, e.g. tapping the orb."""
        self._bus.emit(InputEvent(kind=InputKind(kind), source=InputSource.POINTER))

    @Slot(str)
    def showPanel(self, panel: str) -> None:
        self._bus.emit(InputEvent(kind=InputKind.SHOW_PANEL, source=InputSource.POINTER, target=panel))

    @Slot(str)
    def command(self, name: str) -> None:
        self._bus.emit(CommandEvent(command=Command(name), source=InputSource.POINTER))

    @Slot(str)
    def say(self, text: str) -> None:
        self._say(text)

    @Slot()
    def collapse(self) -> None:
        """The header's collapse button: stop listening if needed, then close the panel."""
        if self._state.listening:
            self._bus.emit(InputEvent(kind=InputKind.DISMISS, source=InputSource.POINTER))
        if self._state.expanded:
            self._bus.emit(InputEvent(kind=InputKind.DISMISS, source=InputSource.POINTER))

    @Slot()
    def approve(self) -> None:
        self._sheet_focus = "approve"
        self._decide("APPROVED")

    @Slot()
    def reject(self) -> None:
        self._sheet_focus = "reject"
        self._decide("REJECTED")

    @Slot()
    def dismissSheet(self) -> None:
        """Close the sheet without deciding; the approval stays pending."""
        if self._sheet_open():
            self._sheet_deferred = True
            self._refresh_sheet()

    @Slot()
    def showApprovals(self) -> None:
        if not self._approvals:
            self._say("Nothing waiting for approval.")
            return
        self._sheet_deferred = False
        if not self._state.expanded:
            self._set_state(replace(self._state, expanded=True))
        self._refresh_sheet()

    @Slot(str)
    def openCommandBox(self, seed: str = "", keep_error: bool = False) -> None:
        """Open the command box, optionally with text already typed (type-ahead, or a failed ask)."""
        if self._sheet_open() and self._state.expanded:
            return  # the confirmation sheet has the keyboard
        if not keep_error:
            self._box_error = ""
        self._box_open, self._box_seed = True, seed
        if not self._state.expanded:
            self._set_state(replace(self._state, expanded=True, listening=False))
        self.commandBoxChanged.emit()
        self.commandBoxOpened.emit(seed)

    @Slot(str, result=bool)
    def typeAhead(self, text: str) -> bool:
        """A printable key no shortcut uses, typed while the panel is open: start a question with it."""
        if not self._state.expanded or self._box_open or self._sheet_open():
            return False
        if len(text) != 1 or not text.isprintable() or text.isspace():
            return False
        self.openCommandBox(text)
        return True

    @Slot()
    def closeCommandBox(self) -> None:
        if self._box_open:
            self._box_open, self._box_seed, self._box_error = False, "", ""
            self.commandBoxChanged.emit()

    @Slot(str, result=bool)
    def submit(self, text: str) -> bool:
        """Send a question; False (and the box keeps the text) when it can't be sent."""
        return self._submit(text, source="typed")

    def _submit(self, text: str, source: str) -> bool:
        if self._speech is not None:
            self._speech.stop()  # a new question interrupts the previous answer
        text = text.strip()
        if not text:
            return False
        if self._live and self._service is not ServiceState.CONNECTED:
            self._box_error = SERVICE_OFFLINE
            self.commandBoxChanged.emit()
            return False
        ask = AskRequested(text=text, source=source)
        self.exchanges.upsert({"exchangeId": ask.ask_id, "prompt": text, "text": "", "done": False,
                               "fallback": False, "error": "", "outcome": ""})
        self._waiting.add(ask.ask_id)
        self._box_seed, self._box_error = "", ""
        self.commandBoxChanged.emit()
        self.repliesChanged.emit()
        self._bus.emit(ask)
        return True

    @Slot()
    def toggleSpeech(self) -> None:
        self._settings.speak_replies = not self._settings.speak_replies
        if not self._settings.speak_replies and self._speech is not None:
            self._speech.stop()
        self._store.save(self._settings)
        self.settingsChanged.emit()

    @Slot()
    def toggleReplies(self) -> None:
        self._settings.show_replies = not self._settings.show_replies
        self._store.save(self._settings)
        self.settingsChanged.emit()

    @Slot()
    def newConversation(self) -> None:
        """Start over: the next question opens a new conversation in the engine."""
        self.exchanges.clear()
        self._assembler.clear()
        self._ask_for_reply.clear()
        self._waiting.clear()
        self._completed.clear()
        self._last_reply = ""
        self.repliesChanged.emit()
        self._bus.emit(NewConversation())

    @Slot()
    def collapseFinished(self) -> None:
        if not self._state.expanded:
            self.collapseDone.emit()

    # --- properties for QML -------------------------------------------------

    expanded = Property(bool, lambda self: self._state.expanded, notify=expandedChanged)
    listening = Property(bool, lambda self: self._state.listening, notify=stateChanged)
    panel = Property(str, lambda self: self._state.panel, notify=stateChanged)
    panelIndex = Property(int, lambda self: self._state.panel_index, notify=stateChanged)
    zoom = Property(float, lambda self: self._state.zoom, notify=zoomChanged)
    panels = Property(list, lambda self: list(PANELS), constant=True)
    panelTitles = Property(list, lambda self: [PANEL_TITLES[p] for p in PANELS], constant=True)
    keyHelp = Property(list, lambda self: [{"keys": k, "action": a} for k, a in KEY_HELP], constant=True)

    levels = Property(list, lambda self: list(self._levels), notify=levelsChanged)
    level = Property(float, lambda self: self._level, notify=levelsChanged)
    #: MIC LIVE: the waveform reads the mic, or voice is recording what was said.
    micLive = Property(bool, lambda self: self._mic_live or self._voice_state in (VoiceState.RECORDING,
                                                                                  VoiceState.TRANSCRIBING),
                       notify=micLiveChanged)
    camLive = Property(bool, lambda self: self._camera is CameraState.LIVE, notify=cameraChanged)
    cameraState = Property(str, lambda self: self._camera.value, notify=cameraChanged)
    #: The orb ring turns to the danger colour while the microphone (voice included) or the camera is live.
    sensorLive = Property(bool, lambda self: self._mic_live or self._voice_state in MIC_OPEN
                          or self._camera is CameraState.LIVE, notify=micLiveChanged)
    voiceState = Property(str, lambda self: self._voice_state.value, notify=voiceChanged)
    voiceLabel = Property(str, lambda self: VOICE_LABELS[self._voice_state], notify=voiceChanged)
    #: Waiting for the wake word: the mic is open but only the wake-word model hears it.
    voiceListening = Property(bool, lambda self: self._voice_state is VoiceState.LISTENING, notify=voiceChanged)

    alwaysOnTop = Property(bool, lambda self: self._settings.always_on_top, notify=settingsChanged)
    showFps = Property(bool, lambda self: self._settings.show_fps, notify=settingsChanged)
    opaque = Property(bool, lambda self: self._settings.opaque, notify=settingsChanged)
    audioSource = Property(str, lambda self: self._settings.audio_source, notify=settingsChanged)
    gesturesEnabled = Property(bool, lambda self: self._settings.gestures_enabled, notify=settingsChanged)

    runningJobs = Property(int, lambda self: self._running, notify=statsChanged)
    connectedConnectors = Property(int, lambda self: self._connected, notify=statsChanged)
    totalConnectors = Property(int, lambda self: len(self._connector_states), notify=statsChanged)
    fps = Property(float, lambda self: self._fps, notify=fpsChanged)

    live = Property(bool, lambda self: self._live, constant=True)
    serviceState = Property(str, lambda self: self._service.value, notify=serviceChanged)
    serviceLabel = Property(str, lambda self: SERVICE_CHIPS[self._service][0], notify=serviceChanged)
    serviceTone = Property(str, lambda self: SERVICE_CHIPS[self._service][1], notify=serviceChanged)
    serviceDetail = Property(str, lambda self: self._service_detail, notify=serviceChanged)
    pendingApprovals = Property(int, lambda self: len(self._approvals), notify=approvalsChanged)
    sheetVisible = Property(bool, lambda self: self._sheet_open(), notify=sheetChanged)
    sheetFocus = Property(str, lambda self: self._sheet_focus, notify=sheetChanged)
    sheetBusy = Property(bool, lambda self: self._sheet_busy, notify=sheetChanged)
    approval = Property("QVariantMap", lambda self: dict(self._approvals.get(self._sheet_id or "", {})),
                        notify=sheetChanged)

    commandBoxOpen = Property(bool, lambda self: self._box_open, notify=commandBoxChanged)
    commandSeed = Property(str, lambda self: self._box_seed, notify=commandBoxChanged)
    commandError = Property(str, lambda self: self._box_error, notify=commandBoxChanged)
    showReplies = Property(bool, lambda self: self._settings.show_replies, notify=settingsChanged)
    speakReplies = Property(bool, lambda self: self._settings.speak_replies, notify=settingsChanged)
    replyActive = Property(bool, lambda self: bool(self._waiting), notify=repliesChanged)
    lastReply = Property(str, lambda self: self._last_reply, notify=repliesChanged)
    exchangeCount = Property(int, lambda self: self.exchanges.rowCount(), notify=repliesChanged)
    usage = Property("QVariantMap", lambda self: dict(self._usage), notify=usageChanged)

    exchangeModel = Property(QObject, lambda self: self.exchanges, constant=True)
    jobModel = Property(QObject, lambda self: self.jobs, constant=True)
    connectorModel = Property(QObject, lambda self: self.connectors, constant=True)
    noticeModel = Property(QObject, lambda self: self.notices, constant=True)
