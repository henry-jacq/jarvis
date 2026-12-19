"""The MediaPipe hand model: one pinned file, fetched only when the user asks.

"No silent network calls": nothing here runs at import time or app start. The
model is downloaded only by ``jarvis desktop --get-gesture-model`` (or an explicit
``download_model()`` call), from one versioned URL, and must match the pinned SHA-256.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from pathlib import Path

from jarvis.kernel.config import jarvis_home

log = logging.getLogger(__name__)

MODEL_FILE = "hand_landmarker.task"
#: Versioned (".../float16/1/...") rather than ".../latest/...", so the hash below stays valid.
MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task"
)
MODEL_SHA256 = "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"
MODEL_SIZE = 7_819_105  # bytes, for the progress line and a sanity cap
_CHUNK = 1 << 16


class ModelError(RuntimeError):
    pass


def model_path() -> Path:
    return jarvis_home() / "models" / MODEL_FILE


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid(path: Path, expected: str = MODEL_SHA256) -> bool:
    return path.is_file() and sha256_of(path) == expected


def ensure_model(download: bool = False) -> Path | None:
    """The verified model file, or None if it is missing (downloads it only when asked)."""
    path = model_path()
    if is_valid(path):
        return path
    if path.exists():
        log.warning("Ignoring %s: its SHA-256 does not match the pinned model.", path)
    if not download:
        return None
    return download_model()


def download_model(url: str = MODEL_URL, expected: str = MODEL_SHA256, dest: Path | None = None) -> Path:
    """Stream the model to a temporary file, verify its hash, then move it into place."""
    import httpx

    dest = dest or model_path()
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    fd, tmp_name = tempfile.mkstemp(prefix=".hand_landmarker-", suffix=".part", dir=dest.parent)
    tmp = Path(tmp_name)
    try:
        received = 0
        with os.fdopen(fd, "wb") as out, httpx.stream("GET", url, follow_redirects=True, timeout=60.0) as response:
            response.raise_for_status()
            for chunk in response.iter_bytes(_CHUNK):
                received += len(chunk)
                if received > MODEL_SIZE * 4:
                    raise ModelError("The model download is far larger than expected; stopped.")
                digest.update(chunk)
                out.write(chunk)
        actual = digest.hexdigest()
        if actual != expected:
            raise ModelError(f"The downloaded model's SHA-256 is {actual}, not the pinned {expected}.")
        os.replace(tmp, dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)
