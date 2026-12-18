from datetime import UTC, datetime
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from jarvis.desktop.config.settings import SettingsStore, UiSettings
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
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
    UiStateChanged,
)
from jarvis.desktop.ui.bridge import WAVE_BARS, HudBridge
from jarvis.desktop.ui.theme import ThemeController


class FakeAudio:
    def __init__(self, available: bool) -> None:
        self.available = available
        self.requests: list[str] = []

    def set_source(self, source: str) -> str:
        self.requests.append(source)
        return source if (source == "fake" or self.available) else "fake"


@pytest.fixture
def setup(qapp: object, tmp_path: Path, themes_dir: Path) -> tuple[EventBus, HudBridge, SettingsStore]:
    bus = EventBus()
    store = SettingsStore(tmp_path / "settings.json")
    hud = HudBridge(bus, ThemeController("holodesk-blue", themes_dir), UiSettings(), store,
                    audio=FakeAudio(available=True))
    return bus, hud, store


def key_event(kind: InputKind, **kw: object) -> InputEvent:
    return InputEvent(kind=kind, source=InputSource.GESTURE, **kw)  # type: ignore[arg-type]


async def test_input_events_drive_state_and_signals(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    expanded: list[bool] = []
    hud.expandedChanged.connect(lambda: expanded.append(hud.property("expanded")))
    states: list[UiStateChanged] = []
    bus.subscribe(UiStateChanged, states.append)

    await bus.publish(key_event(InputKind.WAKE))
    await bus.publish(key_event(InputKind.NEXT_PANEL))
    await bus.drain()

    assert expanded == [True]
    assert hud.property("listening") is True
    assert hud.property("panel") == "jobs"
    assert hud.property("panelIndex") == 1
    assert [s.panel for s in states] == ["home", "jobs"]


async def test_effects_become_signals(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    got: list[object] = []
    hud.selectRequested.connect(lambda: got.append("select"))
    hud.focusStep.connect(lambda n: got.append(("focus", n)))
    hud.moveRequested.connect(lambda dx, dy: got.append(("move", dx, dy)))

    await bus.publish(key_event(InputKind.SELECT))  # opens
    await bus.publish(key_event(InputKind.SELECT))  # selects
    await bus.publish(key_event(InputKind.FOCUS_PREV))
    await bus.publish(key_event(InputKind.MOVE, dx=5, dy=6))

    assert got == ["select", ("focus", -1), ("move", 5.0, 6.0)]


async def test_key_slot_puts_the_mapped_event_on_the_bus(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    seen: list[InputEvent] = []
    bus.subscribe(InputEvent, seen.append)

    assert hud.key(Qt.Key.Key_Space.value, 0, False) is True
    assert hud.key(Qt.Key.Key_Z.value, 0, False) is False
    await bus.drain()

    assert [e.kind for e in seen] == [InputKind.WAKE]
    assert seen[0].source is InputSource.KEYBOARD


async def test_pointer_and_panel_slots(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    hud.pointer("select")
    hud.showPanel("settings")
    await bus.drain()
    assert hud.property("expanded") and hud.property("panel") == "settings"


async def test_collapse_button_stops_listening_and_closes(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    await bus.publish(key_event(InputKind.WAKE))
    hud.collapse()
    await bus.drain()
    assert not hud.property("expanded") and not hud.property("listening")

    done: list[bool] = []
    hud.collapseDone.connect(lambda: done.append(True))
    hud.collapseFinished()
    assert done == [True]


async def test_commands_toggle_settings_and_persist(setup) -> None:  # noqa: ANN001
    bus, hud, store = setup
    notices: list[Notice] = []
    bus.subscribe(Notice, notices.append)

    for command in (Command.TOGGLE_PIN, Command.TOGGLE_FPS, Command.TOGGLE_OPAQUE, Command.CYCLE_THEME):
        await bus.publish(CommandEvent(command=command, source=InputSource.KEYBOARD))
    await bus.drain()

    assert hud.property("alwaysOnTop") and hud.property("showFps") and hud.property("opaque")
    saved = store.load()
    assert (saved.always_on_top, saved.show_fps, saved.opaque, saved.theme) == (True, True, True, "holodesk-ember")
    assert any("Pinned" in n.text for n in notices)
    assert any("Ember" in n.text for n in notices)


async def test_mic_toggle_reports_what_it_got(qapp: object, tmp_path: Path, themes_dir: Path) -> None:
    bus = EventBus()
    audio = FakeAudio(available=False)
    hud = HudBridge(bus, ThemeController("holodesk-blue", themes_dir), UiSettings(),
                    SettingsStore(tmp_path / "s.json"), audio=audio)
    await bus.publish(CommandEvent(command=Command.TOGGLE_MIC, source=InputSource.KEYBOARD))
    assert audio.requests == ["mic"]
    assert hud.property("audioSource") == "fake"  # no mic available, stays synthetic


async def test_quit_command_asks_the_app_to_quit(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    asked: list[bool] = []
    hud.quitRequested.connect(lambda: asked.append(True))
    await bus.publish(CommandEvent(command=Command.QUIT, source=InputSource.KEYBOARD))
    assert asked == [True]


async def test_jobs_connectors_and_notices_fill_the_models(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    shown: list[tuple[str, str]] = []
    hud.noticeShown.connect(lambda text, level: shown.append((text, level)))

    when = datetime(2026, 12, 21, 3, 30, tzinfo=UTC)
    await bus.publish(JobUpdate(job_id="j1", title="Focus", state=JobState.SCHEDULED, next_run=when))
    await bus.publish(JobUpdate(job_id="j2", title="Ride", state=JobState.RUNNING, progress=0.5))
    await bus.publish(JobUpdate(job_id="j2", title="Ride", state=JobState.RUNNING, progress=0.7))
    await bus.publish(ConnectorStatus(connector_id="spotify", name="Spotify", tier="api",
                                      state=ConnectorState.CONNECTED))
    await bus.publish(Notice(text="Deep Focus is playing."))

    jobs = hud.jobs.rows()
    assert [j["jobId"] for j in jobs] == ["j2", "j1"]  # newest first
    assert jobs[0]["progress"] == 0.7
    assert jobs[1]["when"]  # formatted local time
    assert hud.property("runningJobs") == 1
    assert hud.property("connectedConnectors") == 1
    assert hud.notices.rows()[0]["text"] == "Deep Focus is playing."
    assert shown == [("Deep Focus is playing.", "info")]


async def test_audio_levels_scroll_and_flag_the_live_mic(setup) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    await bus.publish(AudioLevel(level=0.4))
    await bus.publish(AudioLevel(level=0.9, live=True))
    levels = hud.property("levels")
    assert len(levels) == WAVE_BARS
    assert levels[-2:] == [0.4, 0.9]
    assert hud.property("level") == 0.9
    assert hud.property("micLive") is True


async def test_listening_times_out(setup, pump) -> None:  # noqa: ANN001
    bus, hud, _ = setup
    hud._listen_timer.setInterval(30)
    await bus.publish(key_event(InputKind.WAKE))
    await pump(0.2)
    await bus.drain()
    assert hud.property("expanded") is True
    assert hud.property("listening") is False
