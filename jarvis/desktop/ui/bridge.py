"""The HUD facade QML talks to: bus events in, Qt properties and signals out.

QML never touches the bus directly. Keys and clicks come in through slots and
go onto the bus as the same events gestures and voice will produce; state the
HUD shows comes back from the bus into the properties below.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from datetime import UTC, datetime
from typing import Literal, Protocol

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
    spoken_outcome,
)
from jarvis.desktop.connectors import (
    TIER_LABELS,
    ActivityLoaded,
    ActivityRequested,
    ActivityView,
    ApprovalView,
    ConnectorDetails,
    ConnectorSettled,
    ConnectRequested,
    DetailsView,
    DisconnectRequested,
    MemorySwitchChange,
    MemorySwitchRequested,
    MemorySwitchState,
    PrivateNotice,
    ResultView,
    RunActionRequested,
    activity_view,
    approval_view,
    aware,
    details_view,
    result_view,
    visible,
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
    ConnectorResult,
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
#: Approve stays off this long after one request replaces another on the open sheet, so a click
#: meant for the first can't approve the second.
SWITCH_GUARD_S = 0.6
#: Longest wait a Qt timer can hold; a later expiry is checked again then.
MAX_TIMER_MS = 24 * 60 * 60 * 1000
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
    #: The sheet shows another request (or none). Its content never changes otherwise.
    approvalSwapped = Signal()
    commandBoxChanged = Signal()
    commandBoxOpened = Signal(str)
    repliesChanged = Signal()
    usageChanged = Signal()
    resultChanged = Signal()
    resultCursorChanged = Signal()
    connectorDetailChanged = Signal()
    memorySwitchChanged = Signal()

    #: Scroll the confirmation sheet's preview, or an opened result, by this many steps.
    previewScroll = Signal(int)
    resultScroll = Signal(int)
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
        self._approvals: dict[str, ApprovalView] = {}
        self._sheet_id: str | None = None
        self._sheet_deferred = False
        self._sheet_focus = "approve"
        self._sheet_busy = False
        self._sheet_shown: str | None = None  # the approval the open sheet is displaying
        self._swapped_to: str | None = None
        self._expiry: dict[str, datetime] = {}
        self._preview_seen: set[str] = set()  # previews scrolled to the end
        self._guard_until = 0.0
        # The result card, and the replies whose private outcome is still on screen.
        self._result: ResultView | None = None
        self._result_index = 0
        self._result_open = False
        self._private_replies: dict[str, Reply] = {}  # ask_id -> reply
        # The Connectors panel's detail view, and the engine's "send memories" switch.
        self._connector_info: dict[str, DetailsView] = {}
        self._connector_open = ""
        self._connector_busy: set[str] = set()
        self._activity: list[ActivityView] = []
        self._activity_note = ""
        self._memories_on: bool | None = None
        self._memories_busy = False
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
        self.connectors = KeyedListModel(
            ["connectorId", "name", "tier", "tierLabel", "connState", "detail", "needsSignIn"], "connectorId",
            parent=self,
        )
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
        self._expiry_timer = QTimer(self)
        self._expiry_timer.setSingleShot(True)
        self._expiry_timer.timeout.connect(self._expiry_due)
        self._guard_timer = QTimer(self)
        self._guard_timer.setSingleShot(True)
        self._guard_timer.setInterval(round(SWITCH_GUARD_S * 1000) + 20)
        self._guard_timer.timeout.connect(self.sheetChanged)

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
        bus.subscribe(ConnectorResult, self._on_result)
        bus.subscribe(PrivateNotice, lambda e: self._tell(e.text, e.ok, private=True))
        bus.subscribe(ConnectorDetails, self._on_connector_details)
        bus.subscribe(ConnectorSettled, self._on_connector_settled)
        bus.subscribe(ActivityLoaded, self._on_activity)
        bus.subscribe(MemorySwitchState, self._on_memory_switch)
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
        self._load_opened_panel(old, new)
        self._clear_what_was_left(old, new)

    def _load_opened_panel(self, old: HudState, new: HudState) -> None:
        """Ask the engine for what the panel that just came into view shows."""
        if not new.expanded or (old.expanded and old.panel == new.panel):
            return
        if new.panel == "usage":
            self._bus.emit(UsageRequested())
        elif new.panel == "settings":
            self._bus.emit(MemorySwitchRequested())

    def _clear_what_was_left(self, old: HudState, new: HudState) -> None:
        """Close what belonged to the last panel, and forget private text when the HUD collapses."""
        if new.panel != old.panel:
            self.closeResult()  # it would cover the panel that was asked for
            self.closeConnector()
        if old.expanded and not new.expanded:
            if self._result is not None and self._result["private"]:
                self.closeResult()
            self._forget_private_replies()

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
        if self._result_takes(event) or self._connector_takes(event):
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
            "name": visible(event.name),
            "tier": event.tier,
            "tierLabel": TIER_LABELS[event.tier],
            "connState": event.state.value,
            "detail": visible(event.detail),
            "needsSignIn": event.needs_sign_in,
        })
        self._connector_states[event.connector_id] = event.state.value
        self._connected = sum(1 for st in self._connector_states.values() if st == ConnectorState.CONNECTED)
        self.statsChanged.emit()
        if event.connector_id == self._connector_open:
            self.connectorDetailChanged.emit()
            self._bus.emit(ActivityRequested(connector_id=event.connector_id))

    def _on_notice(self, event: Notice) -> None:
        text = visible(event.text)
        self.notices.upsert({
            "noticeId": event.id,
            "text": text,
            "level": event.level.value,
            "time": event.ts.astimezone().strftime("%H:%M"),
        })
        self.noticeShown.emit(text, event.level.value)

    def _tell(self, text: str, ok: bool, private: bool) -> None:
        """One line on screen. A private one is shown once and never joins the activity list."""
        level = NoticeLevel.SUCCESS if ok else NoticeLevel.ERROR
        if private:
            self.noticeShown.emit(visible(text), level.value)
        else:
            self._say(text, level)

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
            if event.state is not ServiceState.CONNECTED and self._memories_on is not None:
                self._memories_on, self._memories_busy = None, False  # the engine may change it meanwhile
            self.memorySwitchChanged.emit()

    def _on_approval_requested(self, event: ApprovalRequested) -> None:
        if event.approval_id in self._approvals:
            return  # what the sheet shows is fixed when the request arrives
        row = self._approvals[event.approval_id] = approval_view(event)
        if event.expires_at is not None:
            self._expiry[event.approval_id] = aware(event.expires_at)
        self.approvalsChanged.emit()
        self._sheet_deferred = False
        if not self._state.expanded:
            self._set_state(replace(self._state, expanded=True))
        self._say(f"Approval needed: {(row['title'] or row['label']).rstrip('?.')}.", NoticeLevel.WARNING)
        self._refresh_sheet()

    def _on_approval_resolved(self, event: ApprovalResolved) -> None:
        row = self._approvals.pop(event.approval_id, None)
        if row is None:
            return
        self._expiry.pop(event.approval_id, None)
        self._preview_seen.discard(event.approval_id)
        if event.decision == "EXPIRED":
            self._say(f"Request expired: {(row['title'] or row['label']).rstrip('?.')}. Nothing was done.",
                      NoticeLevel.WARNING)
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
        """Bring the sheet in line with the pending approvals, and tell the QML."""
        self._pick_approval()
        self._present(self._sheet_id if self._sheet_open() else None)
        self._watch_expiry()
        if self._sheet_id != self._swapped_to:
            self._swapped_to = self._sheet_id
            self.approvalSwapped.emit()
        self.sheetChanged.emit()

    def _pick_approval(self) -> None:
        """Keep the current request while it is pending, then move on to the oldest."""
        if self._sheet_id in self._approvals:
            return
        before, self._sheet_id = self._sheet_id, next(iter(self._approvals), None)
        if self._sheet_id == before:
            return
        self._sheet_busy = False
        # Spending, messaging or irreversible: a stray Enter must not approve it.
        row = self._sheet_row()
        self._sheet_focus = "reject" if row and (row["onScreen"] or row["hasPreview"]) else "approve"

    def _present(self, shown: str | None) -> None:
        """The open sheet now displays the request `shown`; None means the sheet is closed."""
        before, self._sheet_shown = self._sheet_shown, shown
        if shown is None:
            return
        if self._box_open:
            self.closeCommandBox()  # Enter must decide the sheet, not send a half-typed question
        if shown == before:
            return
        if self._approvals[shown]["onScreen"]:
            self._bus.emit(ConfirmationShown(approval_id=shown))  # mints its ConfirmToken
        if before is not None:
            self._guard_until = time.monotonic() + SWITCH_GUARD_S
            self._guard_timer.start()

    def _expired(self) -> bool:
        expires = self._expiry.get(self._sheet_id or "")
        return expires is not None and datetime.now(UTC) >= expires

    def _watch_expiry(self) -> None:
        expires = self._expiry.get(self._sheet_id or "")
        left = (expires - datetime.now(UTC)).total_seconds() if expires else 0.0
        if left > 0:
            self._expiry_timer.start(min(MAX_TIMER_MS, int(left * 1000) + 1))
        else:
            self._expiry_timer.stop()

    def _expiry_due(self) -> None:
        self._watch_expiry()
        self.sheetChanged.emit()

    def _approve_blocked(self) -> str:
        """Why Approve is off right now; "" when it can be pressed."""
        row = self._sheet_row()
        if row is None:
            return ""
        if self._expired():
            return "This request has expired. Ask again if you still want it."
        if row["hasPreview"] and self._sheet_id not in self._preview_seen:
            return "Scroll to the end to approve."
        if time.monotonic() < self._guard_until:
            return "This is a new request."
        return ""

    def _sheet_takes(self, event: InputEvent) -> bool:
        """While the sheet is open: SELECT decides, DISMISS closes it, focus keys switch buttons."""
        if not (self._sheet_open() and self._state.expanded):
            return False
        if event.kind is InputKind.SELECT:
            self._decide("APPROVED" if self._sheet_focus == "approve" else "REJECTED")
        elif event.kind is InputKind.DISMISS:
            self.dismissSheet()
        elif event.kind in (InputKind.FOCUS_NEXT, InputKind.FOCUS_PREV) and self._sheet_has_preview():
            self.previewScroll.emit(1 if event.kind is InputKind.FOCUS_NEXT else -1)
        elif event.kind in _SHEET_FOCUS_KINDS:
            self._sheet_focus = "reject" if self._sheet_focus == "approve" else "approve"
            self.sheetChanged.emit()
        else:
            return False
        return True

    def _sheet_row(self) -> ApprovalView | None:
        return self._approvals.get(self._sheet_id or "")

    def _sheet_has_preview(self) -> bool:
        row = self._sheet_row()
        return row is not None and row["hasPreview"]

    def _decide(self, decision: Literal["APPROVED", "REJECTED"]) -> None:
        row = self._sheet_row()
        if row is None or self._sheet_busy:
            return
        if decision == "APPROVED" and self._approve_blocked():
            self.sheetChanged.emit()  # the sheet says why
            return
        self._sheet_busy = True
        self.sheetChanged.emit()
        self._bus.emit(ApprovalDecision(
            approval_id=row["approvalId"],
            execution_id=row["executionId"],
            decision=decision,
            on_screen_only=row["onScreen"],
            tool_name=row["tool"] or None,
        ))

    # --- connector results ---------------------------------------------------------

    def _on_result(self, event: ConnectorResult) -> None:
        has_card = bool(event.items or event.link)
        if has_card:
            self._show_result(result_view(event))
        if event.execution_id and event.text:
            # Approved on the sheet: no assistant reply carries this line, so it is said here.
            if not has_card:
                self._tell(event.text, event.ok, event.private)
            self.speak(event.text)
        if event.connector_id == self._connector_open:
            self._bus.emit(ActivityRequested(connector_id=event.connector_id))

    def _show_result(self, result: ResultView) -> None:
        self._result, self._result_index, self._result_open = result, 0, False
        self.resultChanged.emit()
        self.resultCursorChanged.emit()

    def _result_takes(self, event: InputEvent) -> bool:
        """While a result card is up: arrows move or scroll, Enter opens a row, Esc goes back, then closes."""
        if self._result is None or not self._state.expanded or self._state.listening:
            return False
        if event.kind is InputKind.DISMISS:
            self._leave_result()
        elif event.kind is InputKind.SELECT:
            self._toggle_result_row()
        elif event.kind is InputKind.FOCUS_NEXT:
            self._step_result(1)
        elif event.kind is InputKind.FOCUS_PREV:
            self._step_result(-1)
        else:
            return False
        return True

    def _leave_result(self) -> None:
        if self._result_open:
            self.closeResultRow()
        else:
            self.closeResult()

    def _toggle_result_row(self) -> None:
        if self._result_open:
            self.closeResultRow()
        else:
            self.openResultRow(self._result_index)

    def _step_result(self, step: int) -> None:
        """Scroll the open row, or move the highlight to the next one (it wraps)."""
        rows = self._result["rows"] if self._result else []
        if self._result_open:
            self.resultScroll.emit(step)
        elif rows:
            self._result_index = (self._result_index + step) % len(rows)
            self.resultCursorChanged.emit()

    def _forget_private_replies(self) -> None:
        """Take private outcomes (mail, calendar, files) off the reply list and out of memory."""
        for ask_id, reply in self._private_replies.items():
            reply.forget_outcome()
            if self.exchanges.find(ask_id) is not None:
                self.exchanges.upsert({"exchangeId": ask_id, "outcome": ""})
        self._private_replies.clear()

    # --- the Connectors panel's detail view ----------------------------------------

    def _on_connector_details(self, event: ConnectorDetails) -> None:
        self._connector_info[event.connector_id] = details_view(event.info)
        if event.connector_id == self._connector_open:
            self.connectorDetailChanged.emit()

    def _on_connector_settled(self, event: ConnectorSettled) -> None:
        self._connector_busy.discard(event.connector_id)
        self.connectorDetailChanged.emit()

    def _on_activity(self, event: ActivityLoaded) -> None:
        if event.connector_id != self._connector_open:
            return
        self._activity = activity_view(event.rows)
        self._activity_note = event.error or ("" if event.rows else "Nothing yet.")
        self.connectorDetailChanged.emit()

    def _connector_takes(self, event: InputEvent) -> bool:
        """Esc leaves the detail view before it closes the panel."""
        if not self._connector_open or not self._state.expanded or self._state.listening:
            return False
        if event.kind is not InputKind.DISMISS:
            return False
        self.closeConnector()
        return True

    def _connector_detail(self) -> dict[str, object]:
        row = self.connectors.find(self._connector_open) if self._connector_open else None
        if row is None:
            return {}
        info = self._connector_info.get(self._connector_open) or details_view({})
        return {**row, **info, "busy": self._connector_open in self._connector_busy,
                "activity": self._activity, "activityNote": self._activity_note}

    def _on_memory_switch(self, event: MemorySwitchState) -> None:
        self._memories_on, self._memories_busy = event.on, False
        self.memorySwitchChanged.emit()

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
            "outcome": visible(reply.outcome),
        })
        if reply.done:
            self._waiting.discard(ask_id)
            self._last_reply = reply.text or reply.error or ("Answered privately." if reply.private else reply.outcome)
            if reply.private and reply.outcome:
                self._private_replies[ask_id] = reply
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
        if outcome := spoken_outcome(reply):
            self.speak(outcome)  # queued after the text; Piper is local, so private ones are fine

    def speak(self, text: str) -> None:
        """Speak a whole text: a reply that didn't stream, an outcome, or an approved action's result.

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
        self.closeResult()  # Esc would only step back out of these
        self.closeConnector()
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

    @Slot(str, bool)
    def previewSeen(self, approval_id: str, seen: bool) -> None:
        """The sheet reports whether this request's whole preview has been on screen."""
        if approval_id != self._sheet_id or seen == (approval_id in self._preview_seen):
            return
        if seen:
            self._preview_seen.add(approval_id)
        else:
            self._preview_seen.discard(approval_id)
        self.sheetChanged.emit()

    @Slot()
    def closeResult(self) -> None:
        """Close the result card and forget what it showed."""
        if self._result is None:
            return
        self._result, self._result_index, self._result_open = None, 0, False
        self.resultCursorChanged.emit()
        self.resultChanged.emit()
        self._forget_private_replies()

    @Slot(int)
    def openResultRow(self, index: int) -> None:
        if self._result is not None and 0 <= index < len(self._result["rows"]):
            self._result_index, self._result_open = index, True
            self.resultCursorChanged.emit()

    @Slot()
    def closeResultRow(self) -> None:
        if self._result_open:
            self._result_open = False
            self.resultCursorChanged.emit()

    @Slot(str)
    def openConnector(self, connector_id: str) -> None:
        if self.connectors.find(connector_id) is None:
            return
        self._connector_open = connector_id
        self._activity, self._activity_note = [], "Loading…"
        self.connectorDetailChanged.emit()
        self._bus.emit(ActivityRequested(connector_id=connector_id))

    @Slot(int)
    def openConnectorAt(self, index: int) -> None:
        rows = self.connectors.rows()
        if 0 <= index < len(rows):
            self.openConnector(rows[index]["connectorId"])

    @Slot()
    def closeConnector(self) -> None:
        if self._connector_open:
            self._connector_open, self._activity, self._activity_note = "", [], ""
            self.connectorDetailChanged.emit()

    @Slot()
    def toggleConnection(self) -> None:
        """Connect or Disconnect, for the connector in the detail view."""
        row = self.connectors.find(self._connector_open) if self._connector_open else None
        if row is None or not row["needsSignIn"] or self._connector_open in self._connector_busy:
            return
        self._connector_busy.add(self._connector_open)
        self.connectorDetailChanged.emit()
        request = DisconnectRequested if row["connState"] == ConnectorState.CONNECTED else ConnectRequested
        self._bus.emit(request(connector_id=self._connector_open))

    @Slot(str)
    def runAction(self, name: str) -> None:
        """Start one of the open connector's actions that needs no details."""
        info = self._connector_info.get(self._connector_open)
        if info and any(action["name"] == name and action["runnable"] for action in info["actions"]):
            self._bus.emit(RunActionRequested(name=name))

    @Slot()
    def toggleMemories(self) -> None:
        """Flip the engine's "send memories" setting; the row then shows what the engine saved."""
        if self._memories_on is None or self._memories_busy:
            return
        self._memories_busy = True
        self.memorySwitchChanged.emit()
        self._bus.emit(MemorySwitchChange(on=not self._memories_on))

    def _memories_label(self) -> str:
        if self._memories_on is None:
            offline = self._service not in (ServiceState.CONNECTED, ServiceState.DEMO)
            return "Engine offline" if offline else "Unavailable"
        if self._memories_busy:
            return "Saving…"
        return "On" if self._memories_on else "Off"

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
        self._forget_private_replies()  # the last private answer goes when the next question comes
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
        self._private_replies.clear()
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
    approval = Property("QVariantMap", lambda self: dict(self._sheet_row() or {}), notify=approvalSwapped)
    approveBlocked = Property(str, lambda self: self._approve_blocked(), notify=sheetChanged)
    sheetExpired = Property(bool, lambda self: self._expired(), notify=sheetChanged)

    resultVisible = Property(bool, lambda self: self._result is not None, notify=resultChanged)
    result = Property("QVariantMap", lambda self: dict(self._result or {}), notify=resultChanged)
    resultIndex = Property(int, lambda self: self._result_index, notify=resultCursorChanged)
    resultOpen = Property(bool, lambda self: self._result_open, notify=resultCursorChanged)
    connectorOpen = Property(bool, lambda self: bool(self._connector_open), notify=connectorDetailChanged)
    connectorDetail = Property("QVariantMap", lambda self: self._connector_detail(), notify=connectorDetailChanged)
    memoriesLabel = Property(str, lambda self: self._memories_label(), notify=memorySwitchChanged)
    memoriesReady = Property(bool, lambda self: self._memories_on is not None and not self._memories_busy,
                             notify=memorySwitchChanged)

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
