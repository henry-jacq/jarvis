"""The capture process's failure paths and the pinned model download, without a camera or network."""

from __future__ import annotations

import hashlib
import queue
import sys
import threading
import types
from pathlib import Path

import pytest

from jarvis.desktop.gesture import capture, model
from jarvis.desktop.gesture.capture import CaptureSettings, CaptureStatus, run_capture


def _drain(q: queue.Queue) -> list[str]:
    out = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return [m.state for m in out if isinstance(m, CaptureStatus)]


def test_no_model_means_model_missing(tmp_path: Path) -> None:
    q: queue.Queue = queue.Queue(maxsize=10)
    run_capture(CaptureSettings(model_path=tmp_path / "missing.task"), q, threading.Event())
    assert _drain(q) == ["starting", "model_missing"]


def test_a_camera_that_will_not_open_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_file = tmp_path / "hand.task"
    model_file.write_bytes(b"x")

    class Closed:
        def isOpened(self) -> bool:
            return False

    fake_cv2 = types.SimpleNamespace(CAP_DSHOW=700, CAP_ANY=0, CAP_PROP_FPS=5, VideoCapture=lambda *a: Closed())
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    q: queue.Queue = queue.Queue(maxsize=10)
    run_capture(CaptureSettings(model_path=model_file), q, threading.Event())
    assert _drain(q) == ["starting", "no_camera", "off"]


def test_a_camera_that_gives_no_image_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    model_file = tmp_path / "hand.task"
    model_file.write_bytes(b"x")
    released = []

    class Blank:
        def isOpened(self) -> bool:
            return True

        def set(self, *_a: object) -> None:
            pass

        def read(self) -> tuple[bool, None]:
            return False, None

        def release(self) -> None:
            released.append(True)

    fake_cv2 = types.SimpleNamespace(CAP_DSHOW=700, CAP_ANY=0, CAP_PROP_FPS=5, VideoCapture=lambda *a: Blank())
    monkeypatch.setitem(sys.modules, "cv2", fake_cv2)
    q: queue.Queue = queue.Queue(maxsize=10)
    run_capture(CaptureSettings(model_path=model_file), q, threading.Event())
    assert _drain(q) == ["starting", "open_failed", "off"]
    assert released == [True]


def test_landmarker_results_become_hand_frames() -> None:
    point = types.SimpleNamespace(x=0.1, y=0.2, z=-0.3)
    category = types.SimpleNamespace(category_name="Left", score=0.9)
    result = types.SimpleNamespace(hand_landmarks=[[point] * 21], handedness=[[category]])
    frame = capture.to_hand_frame(result, t_frame=1.0, t_landmarks=1.01, width=640, height=480)
    assert len(frame.hands) == 1 and frame.hands[0].handedness == "Left"
    assert frame.hands[0].landmarks[0] == (0.1, 0.2, -0.3) and len(frame.hands[0].landmarks) == 21
    assert (frame.width, frame.height, frame.t_landmarks) == (640, 480, 1.01)
    assert capture.to_hand_frame(types.SimpleNamespace(hand_landmarks=[], handedness=[]), 2.0, 2.0, 1, 1).hands == ()


class _FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *_a: object) -> None:
        pass

    def raise_for_status(self) -> None:
        pass

    def iter_bytes(self, size: int):  # noqa: ANN201
        for i in range(0, len(self._body), size):
            yield self._body[i:i + size]


def test_download_verifies_the_hash_before_installing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    body = b"pretend model bytes" * 100
    good = hashlib.sha256(body).hexdigest()
    monkeypatch.setattr(httpx, "stream", lambda *a, **k: _FakeResponse(body))
    dest = tmp_path / "models" / "hand_landmarker.task"

    with pytest.raises(model.ModelError, match="SHA-256"):
        model.download_model(expected="0" * 64, dest=dest)
    assert not dest.exists() and list(dest.parent.iterdir()) == []  # no partial file left

    assert model.download_model(expected=good, dest=dest) == dest
    assert model.is_valid(dest, good)


def test_ensure_model_never_downloads_unless_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JARVIS_HOME", str(tmp_path))
    monkeypatch.setattr(model, "download_model", lambda *a, **k: pytest.fail("downloaded without being asked"))
    assert model.ensure_model() is None
    model.model_path().parent.mkdir(parents=True)
    model.model_path().write_bytes(b"tampered")
    assert model.ensure_model() is None  # wrong hash is ignored, not used


def test_the_pinned_url_is_versioned() -> None:
    assert "/float16/1/" in model.MODEL_URL and "latest" not in model.MODEL_URL
    assert len(model.MODEL_SHA256) == 64
