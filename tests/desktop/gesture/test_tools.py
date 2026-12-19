"""Record and bench tooling with fakes: no camera, no MediaPipe."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QObject
from PySide6.QtQuick import QQuickItem

from jarvis.desktop import app as desktop_app
from jarvis.desktop.gesture import bench
from jarvis.desktop.gesture.capture import CaptureStatus
from jarvis.desktop.gesture.recording import FIXTURE_NAMES, load_fixture
from jarvis.desktop.gesture.source import hit_to_input
from jarvis.desktop.gesture.tools import BenchSession, RecordSession
from jarvis.desktop.gesture.types import Gesture, GestureHit, Hand, HandFrame
from jarvis.desktop.ui.gesture_debug import GestureDebug
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import CameraState, CameraStatus, InputEvent

HAND = Hand(landmarks=tuple((0.3 + i * 0.01, 0.4 + i * 0.01, 0.0) for i in range(21)), handedness="Right")


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


class FakeSource:
    def __init__(self) -> None:
        self.observers = []
        self.last_status = CaptureStatus("live", width=1280, height=720, camera_fps=30.0)

    def add_observer(self, observer) -> None:  # noqa: ANN001
        self.observers.append(observer)

    def feed(self, frame: HandFrame, hits=(), events=()) -> None:  # noqa: ANN001
        for observer in self.observers:
            observer(frame, list(hits), list(events))


# --- CLI ------------------------------------------------------------------


def test_tool_flags_parse_and_validate() -> None:
    args = desktop_app.parse_args(["--gesture-record", "open_wake", "--seconds", "4", "--gesture-debug"])
    assert (args.gesture_record, args.seconds, args.gesture_debug) == ("open_wake", 4.0, True)
    args = desktop_app.parse_args(["--gesture-bench", "600", "--idle"])
    assert (args.gesture_bench, args.idle) == (600.0, True)
    for bad in (["--idle"], ["--gesture-record", "Bad Name"], ["--gesture-record", "x", "--gesture-bench", "5"],
                ["--gesture-bench", "0"]):
        with pytest.raises(SystemExit):
            desktop_app.parse_args(bad)


def test_record_list_prints_every_planned_fixture(capsys: pytest.CaptureFixture[str]) -> None:
    assert desktop_app.main(["--gesture-record-list"]) == 0
    out = capsys.readouterr().out
    assert all(name in out for name in FIXTURE_NAMES) and len(FIXTURE_NAMES) == 13


# --- recorder ---------------------------------------------------------------


async def test_recorder_counts_down_records_and_writes_a_fixture(tmp_path: Path) -> None:
    bus, clock, source, debug = EventBus(), Clock(), FakeSource(), GestureDebug()
    results: list[tuple[int, str]] = []
    session = RecordSession(source, debug, bus, "open_wake", 2.0, tmp_path, lambda c, m: results.append((c, m)), clock)
    session.start()
    assert debug.banner == "STARTING CAMERA"
    source.feed(HandFrame(t_frame=clock.t, hands=(HAND,)))  # before LIVE: ignored
    await bus.publish(CameraStatus(state=CameraState.LIVE))
    assert session.phase == "countdown" and debug.banner.startswith("GET READY") and debug.countdown == 3
    clock.t += 3.05
    session.tick()
    assert session.phase == "recording" and debug.banner == "RECORDING open_wake"
    for i in range(10):
        source.feed(HandFrame(t_frame=clock.t + i / 30, hands=(HAND,) if i % 2 else (), t_landmarks=clock.t + i / 30 + 0.01,
                              width=1280, height=720), hits=[GestureHit(Gesture.WAKE, clock.t)] if i == 5 else [])
    clock.t += 2.1
    session.tick()
    assert results and results[0][0] == 0, results
    meta, frames = load_fixture(tmp_path / "open_wake.json")
    assert len(frames) == 10 and frames[0].t_frame == 0.0 and len(frames[1].hands[0].landmarks) == 21
    assert meta["gestures_seen"] == ["wake"] and meta["camera"]["width"] == 1280 and meta["hint"]
    assert debug.banner == ""


async def test_recorder_stops_on_camera_problems_and_timeouts(tmp_path: Path) -> None:
    bus, clock, source = EventBus(), Clock(), FakeSource()
    results: list[tuple[int, str]] = []
    RecordSession(source, GestureDebug(), bus, "x", 1.0, tmp_path, lambda c, m: results.append((c, m)), clock).start()
    await bus.publish(CameraStatus(state=CameraState.NO_CAMERA, detail="No camera at index 0."))
    assert results[0][0] == 1 and "no_camera" in results[0][1]

    results.clear()
    session = RecordSession(source, GestureDebug(), bus, "y", 1.0, tmp_path, lambda c, m: results.append((c, m)), clock)
    session.start()
    clock.t += 61
    session.tick()
    assert results[0][0] == 1 and not list(tmp_path.glob("*.json"))


# --- bench ------------------------------------------------------------------


def test_percentiles_and_verdicts() -> None:
    assert bench.percentiles([]) == {"count": 0, "p50": 0.0, "p95": 0.0, "p99": 0.0}
    p = bench.percentiles([i / 1000 for i in range(1, 101)])  # 1..100 ms
    assert (p["count"], p["p50"], p["p95"], p["p99"]) == (100, 50.0, 95.0, 99.0)

    def latency(p95: float, count: int = 10) -> dict:
        return {"mode": "latency", "latency_ms": {"frame_to_event": {"count": count, "p95": p95}}}

    assert bench.verdict(latency(42.0)) == {"p95_frame_to_event": "PASS"}
    assert bench.verdict(latency(60.0))["p95_frame_to_event"].startswith("PASS (weak camera")
    assert bench.verdict(latency(80.0)) == {"p95_frame_to_event": "FAIL"}
    assert bench.verdict(latency(0.0, count=0))["p95_frame_to_event"].startswith("NO DATA")
    assert bench.verdict({"mode": "idle", "idle": {"share": 0.04}}) == {"idle_false_triggers": "PASS"}
    assert bench.verdict({"mode": "idle", "idle": {"share": 0.05}}) == {"idle_false_triggers": "FAIL"}


async def test_bench_measures_latency_and_hud_response(tmp_path: Path) -> None:
    bus, clock, source = EventBus(), Clock(), FakeSource()
    results: list[tuple[int, str]] = []
    session = BenchSession(source, GestureDebug(), bus, 10.0, False, tmp_path, lambda c, m: results.append((c, m)),
                           requested_fps=60, clock=clock)
    session.start()
    await bus.publish(CameraStatus(state=CameraState.LIVE))
    t0 = clock.t
    for i in range(300):  # 30 fps for 10 s
        t_frame = t0 + i / 30
        clock.t = t_frame + 0.030  # each frame is handled 30 ms after capture
        frame = HandFrame(t_frame=t_frame, hands=(HAND,), t_landmarks=t_frame + 0.020, width=1280, height=720)
        pairs = []
        if i % 30 == 0:
            hit = GestureHit(Gesture.SELECT, t_frame)
            pairs = [(hit, hit_to_input(hit))]
        source.feed(frame, [p[0] for p in pairs], pairs)
        for _hit, event in pairs:
            clock.t += 0.004  # the HUD bridge applies it 4 ms later
            await bus.publish(event)
    clock.t = t0 + 10.05
    session.tick()
    code, message = results[0]
    summary = session.summary
    assert code == 0, message
    lat = summary["latency_ms"]
    assert lat["frame_to_landmarks"]["p95"] == pytest.approx(20.0, abs=0.5)
    assert lat["frame_to_event"]["p95"] == pytest.approx(30.0, abs=0.5)
    assert lat["landmarks_to_event"]["p95"] == pytest.approx(10.0, abs=0.5)
    assert lat["frame_to_hud"]["p95"] == pytest.approx(34.0, abs=0.5)
    assert summary["camera"] == {"resolution": "1280x720", "fps_requested": 60, "fps_reported": 30.0,
                                 "fps_achieved": 30.0, "frames": 300}
    assert summary["events"] == {"select": 10} and summary["verdict"] == {"p95_frame_to_event": "PASS"}
    report = next(tmp_path.glob("gesture-bench-*.json"))
    assert json.loads(report.read_text(encoding="utf-8"))["verdict"] == summary["verdict"]


async def test_idle_bench_counts_windows_with_false_triggers(tmp_path: Path) -> None:
    bus, clock, source = EventBus(), Clock(), FakeSource()
    results: list[tuple[int, str]] = []
    session = BenchSession(source, GestureDebug(), bus, 100.0, True, tmp_path, lambda c, m: results.append((c, m)),
                           clock=clock)
    session.start()
    await bus.publish(CameraStatus(state=CameraState.LIVE))
    t0 = clock.t
    for second in (5.0, 7.0, 55.0):  # two false triggers in window 0, one in window 5
        clock.t = t0 + second
        hit = GestureHit(Gesture.WAKE, clock.t)
        source.feed(HandFrame(t_frame=clock.t, hands=(HAND,)), [hit], [(hit, hit_to_input(hit))])
    clock.t = t0 + 100.0
    session.tick()
    idle = session.summary["idle"]
    assert idle == {"windows": 10, "windows_with_events": 2, "share": 0.2}
    assert session.summary["verdict"] == {"idle_false_triggers": "FAIL"} and results[0][0] == 1


# --- overlay ----------------------------------------------------------------


def _items(root: QQuickItem, name: str) -> list[QQuickItem]:
    """Walk the visual tree (Repeater delegates are visual children, not QObject children)."""
    found, stack = [], [root]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            found.append(item)
        stack.extend(item.childItems())
    return found


async def test_overlay_draws_landmarks_and_banner(make_stack, pump) -> None:  # noqa: ANN001
    debug = GestureDebug()
    stack = make_stack(gesture_debug=debug)
    overlay = stack.window.findChild(QObject, "gestureOverlay")
    # A child window only shows once the HUD window does (the test never shows it), so check the rule itself.
    assert overlay is not None and not overlay.property("showHands") and not overlay.property("showBanner")

    debug.set_active(True)
    second = Hand(landmarks=tuple((0.6, 0.5, 0.0) for _ in range(21)), handedness="Left")
    debug.observe(HandFrame(t_frame=1.0, hands=(HAND, second)), [GestureHit(Gesture.WAKE, 1.0)],
                  {"pose": "open", "armed": True, "armed_left": 7.5})
    debug.set_latency(12.0, 31.5)
    debug._flush()
    await pump()
    assert overlay.property("showHands")
    content = overlay.property("contentItem")
    assert len(_items(content, "landmark")) == 42
    status = _items(content, "gestureStatus")[0].property("text")
    assert "ARMED 7.5" in status and "OPEN" in status
    assert debug.property("lastGesture") == "wake" and debug.property("p95") == 31.5
    first = debug.property("points")[0]
    assert first["x"] == pytest.approx(1.0 - HAND.landmarks[0][0])  # mirrored like a mirror

    debug.set_banner("RECORDING open_wake", 4)
    await pump()
    assert overlay.property("showBanner")
    assert _items(content, "gestureBanner")[0].property("text") == "RECORDING open_wake"
    assert _items(content, "gestureCountdown")[0].property("text") == "4 s"
    assert stack.warnings == []
