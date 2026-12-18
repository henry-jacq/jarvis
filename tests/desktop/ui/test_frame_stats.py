import pytest

from jarvis.desktop.ui.frame_stats import FrameStats


def steady(fps: float, seconds: float, start: float = 0.0) -> list[float]:
    n = int(fps * seconds)
    return [start + i / fps for i in range(n + 1)]


def test_live_fps_counts_the_last_second() -> None:
    stats = FrameStats()
    for t in steady(60, 2.0):
        stats.tick(t)
    assert stats.fps(now=2.0) == pytest.approx(60, abs=1)


def test_summary_of_a_steady_run() -> None:
    stats = FrameStats()
    for t in steady(144, 5.0):
        stats.tick(t)
    s = stats.summary()
    assert s["avg_fps"] == pytest.approx(144, abs=0.5)
    assert s["p95_ms"] == pytest.approx(1000 / 144, abs=0.1)
    assert s["dropped_pct"] == 0.0


def test_hitches_show_up_as_dropped_frames() -> None:
    stats = FrameStats()
    stamps = steady(60, 1.0)
    stamps += [stamps[-1] + 0.1]  # one 100 ms stall
    for t in stamps:
        stats.tick(t)
    s = stats.summary()
    assert s["max_ms"] == pytest.approx(100, abs=0.5)
    assert s["dropped_pct"] > 0


def test_reset_and_empty() -> None:
    stats = FrameStats()
    stats.tick(1.0)
    stats.reset()
    assert stats.summary()["frames"] == 0
    assert stats.fps(now=5.0) == 0
