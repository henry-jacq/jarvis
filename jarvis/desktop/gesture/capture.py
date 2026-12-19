"""The capture process: camera frames in, hand landmarks out. Frames never leave this process.

Runs in a child process (spawn), so OpenCV decoding and MediaPipe inference never
hold the app's GIL. It sends only small picklable messages through a bounded queue
of 2 that drops the oldest: `HandFrame` results and `CaptureStatus` updates.

OpenCV and MediaPipe are imported inside `run_capture`, so importing this module
(as the app does to build a `GestureProcess`) loads neither.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import queue as queue_mod
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jarvis.desktop.gesture.types import Hand, HandFrame

log = logging.getLogger(__name__)

QUEUE_SIZE = 2
#: Camera states reported through CaptureStatus (mirrors jarvis.kernel.events.CameraState).
STARTING, LIVE, NO_CAMERA, OPEN_FAILED, MODEL_MISSING, ERROR, STOPPED = (
    "starting", "live", "no_camera", "open_failed", "model_missing", "error", "off",
)


@dataclass(frozen=True, slots=True)
class CaptureSettings:
    camera_index: int = 0
    target_fps: int = 60
    max_hands: int = 2
    model_path: Path | None = None


@dataclass(frozen=True, slots=True)
class CaptureStatus:
    state: str
    detail: str = ""
    #: LIVE only: what the camera actually delivers (it may ignore the requested fps).
    width: int = 0
    height: int = 0
    camera_fps: float = 0.0


def put_latest(q: Any, item: object) -> None:
    """Put without blocking; when the queue is full, drop the oldest item first."""
    while True:
        try:
            q.put_nowait(item)
            return
        except queue_mod.Full:
            try:
                q.get_nowait()
            except queue_mod.Empty:
                pass


def to_hand_frame(result: Any, t_frame: float, t_landmarks: float, width: int, height: int) -> HandFrame:
    """Convert a MediaPipe HandLandmarkerResult into the picklable contract type."""
    hands = []
    for index, landmarks in enumerate(getattr(result, "hand_landmarks", None) or []):
        label, score = "Right", 1.0
        handedness = getattr(result, "handedness", None) or []
        if index < len(handedness) and handedness[index]:
            category = handedness[index][0]
            label = getattr(category, "category_name", None) or label
            score = float(getattr(category, "score", score) or score)
        points = tuple((float(p.x), float(p.y), float(p.z)) for p in landmarks)
        hands.append(Hand(landmarks=points, handedness=label, score=score))
    return HandFrame(t_frame=t_frame, hands=tuple(hands), t_landmarks=t_landmarks, width=width, height=height)


def _open_camera(cv2: Any, settings: CaptureSettings) -> Any:
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    camera = cv2.VideoCapture(settings.camera_index, backend)
    if camera is None or not camera.isOpened():
        return None
    camera.set(cv2.CAP_PROP_FPS, float(settings.target_fps))
    return camera


def run_capture(settings: CaptureSettings, out_queue: Any, stop_event: Any) -> None:
    """Child-process entry point. Reports problems as CaptureStatus and returns; never raises."""
    put_latest(out_queue, CaptureStatus(STARTING))
    model = settings.model_path
    if model is None or not Path(model).is_file():
        put_latest(out_queue, CaptureStatus(MODEL_MISSING, "Run `jarvis desktop --get-gesture-model` first."))
        return
    camera = landmarker = None
    try:
        import cv2

        camera = _open_camera(cv2, settings)
        if camera is None:
            put_latest(out_queue, CaptureStatus(NO_CAMERA, f"No camera at index {settings.camera_index}."))
            return
        ok, frame = camera.read()
        if not ok or frame is None:
            put_latest(out_queue, CaptureStatus(OPEN_FAILED, "The camera opened but gave no image (in use or blocked?)."))
            return

        import mediapipe as mp_lib
        from mediapipe.tasks.python import BaseOptions, vision

        pending: dict[int, tuple[float, int, int]] = {}  # MediaPipe timestamp (ms) -> (t_frame, width, height)
        lock = threading.Lock()  # the result callback runs on MediaPipe's thread

        def on_result(result: Any, _image: Any, timestamp_ms: int) -> None:
            with lock:
                t_frame, width, height = pending.pop(timestamp_ms, (time.perf_counter(), 0, 0))
                for stale in [ts for ts in pending if ts < timestamp_ms]:
                    pending.pop(stale, None)  # frames MediaPipe skipped while busy
            put_latest(out_queue, to_hand_frame(result, t_frame, time.perf_counter(), width, height))

        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model)),
            running_mode=vision.RunningMode.LIVE_STREAM,
            num_hands=settings.max_hands,
            result_callback=on_result,
        )
        landmarker = vision.HandLandmarker.create_from_options(options)
        height, width = frame.shape[:2]
        put_latest(out_queue, CaptureStatus(
            LIVE, width=int(width), height=int(height), camera_fps=float(camera.get(cv2.CAP_PROP_FPS) or 0.0),
        ))

        last_ts = 0
        while not stop_event.is_set():
            ok, frame = camera.read()
            t_frame = time.perf_counter()
            if not ok or frame is None:
                put_latest(out_queue, CaptureStatus(ERROR, "The camera stopped sending images."))
                return
            height, width = frame.shape[:2]
            timestamp_ms = max(int(t_frame * 1000), last_ts + 1)  # must increase strictly
            last_ts = timestamp_ms
            with lock:
                pending[timestamp_ms] = (t_frame, width, height)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            landmarker.detect_async(mp_lib.Image(image_format=mp_lib.ImageFormat.SRGB, data=rgb), timestamp_ms)
    except Exception as exc:  # report, never crash the child noisily
        put_latest(out_queue, CaptureStatus(ERROR, f"{type(exc).__name__}: {exc}"))
    finally:
        if landmarker is not None:
            try:
                landmarker.close()
            except Exception:
                pass
        if camera is not None:
            camera.release()
        put_latest(out_queue, CaptureStatus(STOPPED))


class GestureProcess:
    """Owns the child process and its queue (spawn context, so it works the same on every OS)."""

    def __init__(self, settings: CaptureSettings, target: Any = run_capture) -> None:
        self._ctx = mp.get_context("spawn")
        self.settings = settings
        self.queue = self._ctx.Queue(maxsize=QUEUE_SIZE)
        self._stop = self._ctx.Event()
        self._target = target
        self._process: Any = None

    def start(self) -> None:
        if self.is_alive():
            return
        self._stop.clear()
        self._process = self._ctx.Process(
            target=self._target, args=(self.settings, self.queue, self._stop), name="jarvis-gesture", daemon=True
        )
        self._process.start()

    def is_alive(self) -> bool:
        return self._process is not None and self._process.is_alive()

    def stop(self, timeout: float = 2.0) -> None:
        if self._process is None:
            return
        self._stop.set()
        self._process.join(timeout)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(1.0)
        self._process = None
