import array
import math
import struct
from statistics import mean

import pytest

from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import AudioLevel, UiStateChanged
from jarvis.desktop.input.audio import LevelMeter, fake_level, rms_level


def sine_pcm(amplitude: float, n: int = 1600) -> bytes:
    samples = array.array("h", (int(amplitude * 32767 * math.sin(i / 5)) for i in range(n)))
    return samples.tobytes()


def test_silence_is_zero() -> None:
    assert rms_level(b"") == 0.0
    assert rms_level(bytes(3200)) == 0.0


def test_full_scale_is_close_to_one_and_quieter_is_lower() -> None:
    loud = rms_level(sine_pcm(1.0))
    quiet = rms_level(sine_pcm(0.01))
    assert loud == pytest.approx(0.95, abs=0.03)  # a full-scale sine is about -3 dBFS
    assert 0.0 < quiet < loud


def test_odd_byte_counts_are_tolerated() -> None:
    assert rms_level(sine_pcm(0.5) + b"\x01") == pytest.approx(rms_level(sine_pcm(0.5)))


def test_float_samples() -> None:
    pcm = struct.pack("<4f", 0.5, -0.5, 0.5, -0.5)
    assert rms_level(pcm, "float32") == pytest.approx((20 * math.log10(0.5) + 60) / 60)


def test_fake_level_stays_in_range_and_is_louder_when_listening() -> None:
    times = [i / 30 for i in range(30 * 20)]
    idle = [fake_level(t, listening=False) for t in times]
    talking = [fake_level(t, listening=True) for t in times]
    assert all(0.0 <= v <= 1.0 for v in idle + talking)
    assert mean(talking) > 2 * mean(idle)
    assert fake_level(1.234, True) == fake_level(1.234, True)  # deterministic


async def test_meter_publishes_synthetic_levels_and_follows_listening(qapp: object) -> None:
    bus = EventBus()
    levels: list[AudioLevel] = []
    bus.subscribe(AudioLevel, levels.append)
    meter = LevelMeter(bus)
    assert meter.source == "fake"

    await bus.publish(UiStateChanged(expanded=True, listening=True, panel="home", zoom=1.0))
    for _ in range(10):
        meter._tick()
    await bus.drain()

    assert len(levels) == 10
    assert all(0.0 <= e.level <= 1.0 and not e.live for e in levels)
    assert meter._listening is True


async def test_switching_back_to_fake_closes_the_mic(qapp: object) -> None:
    meter = LevelMeter(EventBus())
    assert meter.set_source("fake") == "fake"
    assert meter._audio_in is None
