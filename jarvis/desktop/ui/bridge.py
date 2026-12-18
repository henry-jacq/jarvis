"""The HUD facade QML talks to: bus events in, Qt properties and signals out.

QML never touches the bus directly. Keys and clicks come in through slots and
go onto the bus as the same events gestures and voice will produce; state the
HUD shows comes back from the bus into the properties below.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Protocol

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from jarvis.desktop.config.settings import SettingsStore, UiSettings
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    PANELS,
    AudioLevel,
    Command,
    CommandEvent,
    ConnectorState,
    ConnectorStatus,
    InputEvent,
    InputKind,
    InputSource,
    JobState,
    JobUpdate,
    Notice,
    NoticeLevel,
    UiStateChanged,
)
from jarvis.desktop.input.keyboard import KEY_HELP, map_key
from jarvis.desktop.ui.models import KeyedListModel
from jarvis.desktop.ui.state import HudState, reduce
from jarvis.desktop.ui.theme import ThemeController

log = logging.getLogger(__name__)

WAVE_BARS = 64
PANEL_TITLES = {"home": "Home", "jobs": "Jobs", "connectors": "Connectors", "settings": "Settings"}
#: With no voice pipeline yet, listening ends on its own after this long.
LISTEN_TIMEOUT_MS = 8000


class AudioControl(Protocol):
    def set_source(self, source: str) -> str: ...


def format_when(when: datetime | None) -> str:
    return when.astimezone().strftime("%a %H:%M") if when else ""


class HudBridge(QObject):
    expandedChanged = Signal()
    stateChanged = Signal()
    zoomChanged = Signal()
    levelsChanged = Signal()
    micLiveChanged = Signal()
    settingsChanged = Signal()
    statsChanged = Signal()
    fpsChanged = Signal()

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
        self._fps = 0.0
        self._running = 0
        self._connected = 0
        self._connector_states: dict[str, str] = {}
        self._job_states: dict[str, str] = {}

        self.jobs = KeyedListModel(
            ["jobId", "title", "jobState", "progress", "detail", "when"], "jobId", newest_first=True, limit=50,
            parent=self,
        )
        self.connectors = KeyedListModel(["connectorId", "name", "tier", "connState", "detail"], "connectorId",
                                         parent=self)
        self.notices = KeyedListModel(["noticeId", "text", "level", "time"], "noticeId", newest_first=True,
                                      limit=30, parent=self)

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

    def _listen_timed_out(self) -> None:
        self._set_state(replace(self._state, listening=False))

    # --- bus handlers -------------------------------------------------------

    def _on_input(self, event: InputEvent) -> None:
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
                wanted = "fake" if s.audio_source == "mic" else "mic"
                s.audio_source = self._audio.set_source(wanted) if self._audio else "fake"
                if s.audio_source == "mic":
                    self._say("Microphone on. Level only; nothing is recorded.")
                elif wanted == "fake":
                    self._say("Microphone off.")
            case Command.CYCLE_THEME:
                self._theme.cycle()
                s.theme = self._theme.theme_id
                self._say(f"Theme: {self._theme.theme.name}.")
            case Command.QUIT:
                self.quitRequested.emit()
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
        self._levels.pop(0)
        self._levels.append(event.level)
        self._level = event.level
        self.levelsChanged.emit()
        if event.live != self._mic_live:
            self._mic_live = event.live
            self.micLiveChanged.emit()

    def _say(self, text: str, level: NoticeLevel = NoticeLevel.INFO) -> None:
        self._bus.emit(Notice(text=text, level=level))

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
    micLive = Property(bool, lambda self: self._mic_live, notify=micLiveChanged)

    alwaysOnTop = Property(bool, lambda self: self._settings.always_on_top, notify=settingsChanged)
    showFps = Property(bool, lambda self: self._settings.show_fps, notify=settingsChanged)
    opaque = Property(bool, lambda self: self._settings.opaque, notify=settingsChanged)
    audioSource = Property(str, lambda self: self._settings.audio_source, notify=settingsChanged)

    runningJobs = Property(int, lambda self: self._running, notify=statsChanged)
    connectedConnectors = Property(int, lambda self: self._connected, notify=statsChanged)
    totalConnectors = Property(int, lambda self: len(self._connector_states), notify=statsChanged)
    fps = Property(float, lambda self: self._fps, notify=fpsChanged)

    jobModel = Property(QObject, lambda self: self.jobs, constant=True)
    connectorModel = Property(QObject, lambda self: self.connectors, constant=True)
    noticeModel = Property(QObject, lambda self: self.notices, constant=True)
