"""The offline voice models: a pinned manifest, fetched only when the user asks.

"No silent network calls": nothing here runs at import time or app start. The files are
downloaded only by ``jarvis desktop --get-voice-models`` (or an explicit
``download_models()`` call), from versioned URLs (a release tag or a commit revision, never
"latest" or "main"), and each must match its pinned SHA-256 and size. Each file is written
to a temporary name and moved into place only once verified, so a failed download leaves
nothing half-written.

At run time the voice process loads these local files only: the libraries are pointed at
the paths below, and the Hugging Face hub is put in offline mode, so nothing auto-downloads.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from jarvis.kernel.config import jarvis_home

log = logging.getLogger(__name__)

_CHUNK = 1 << 16

OWW_RELEASE = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1"
SILERO_TAG = "v5.1.2"
WHISPER_REPO, WHISPER_REVISION = "Systran/faster-whisper-small.en", "d1d751a5f8271d482d14ca55d9e2deeebbae577f"
PIPER_REPO, PIPER_REVISION = "rhasspy/piper-voices", "496a42ec36e99a5b544de784a102fbbb35b9967d"
PIPER_VOICE = "en_GB-alan-medium"

#: The only hosts the manifest may name (downloads follow their redirects to the hosts' CDNs).
ALLOWED_HOSTS = frozenset({"github.com", "raw.githubusercontent.com", "huggingface.co"})


@dataclass(frozen=True, slots=True)
class ModelFile:
    #: Path under the voice models folder.
    path: str
    url: str
    sha256: str
    size: int
    licence: str
    #: What it is for: "wake", "vad", "stt" or "tts".
    part: str


def _hf(repo: str, revision: str, file: str) -> str:
    return f"https://huggingface.co/{repo}/resolve/{revision}/{file}"


MANIFEST: tuple[ModelFile, ...] = (
    ModelFile("openwakeword/melspectrogram.onnx", f"{OWW_RELEASE}/melspectrogram.onnx",
              "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f", 1_087_958, "Apache-2.0", "wake"),
    ModelFile("openwakeword/embedding_model.onnx", f"{OWW_RELEASE}/embedding_model.onnx",
              "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f", 1_326_578, "Apache-2.0", "wake"),
    ModelFile("openwakeword/hey_jarvis_v0.1.onnx", f"{OWW_RELEASE}/hey_jarvis_v0.1.onnx",
              "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb", 1_271_370, "CC-BY-NC-SA-4.0", "wake"),
    ModelFile("silero/silero_vad.onnx",
              f"https://raw.githubusercontent.com/snakers4/silero-vad/{SILERO_TAG}/src/silero_vad/data/silero_vad.onnx",
              "2623a2953f6ff3d2c1e61740c6cdb7168133479b267dfef114a4a3cc5bdd788f", 2_327_524, "MIT", "vad"),
    ModelFile("whisper-small.en/config.json", _hf(WHISPER_REPO, WHISPER_REVISION, "config.json"),
              "666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae", 2_657, "MIT", "stt"),
    ModelFile("whisper-small.en/tokenizer.json", _hf(WHISPER_REPO, WHISPER_REVISION, "tokenizer.json"),
              "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df", 2_128_466, "MIT", "stt"),
    ModelFile("whisper-small.en/vocabulary.txt", _hf(WHISPER_REPO, WHISPER_REVISION, "vocabulary.txt"),
              "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf", 422_309, "MIT", "stt"),
    ModelFile("whisper-small.en/model.bin", _hf(WHISPER_REPO, WHISPER_REVISION, "model.bin"),
              "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a", 483_545_366, "MIT", "stt"),
    ModelFile(f"piper/{PIPER_VOICE}.onnx",
              _hf(PIPER_REPO, PIPER_REVISION, f"en/en_GB/alan/medium/{PIPER_VOICE}.onnx"),
              "149984ff0aedb53d9d5a0051f5ce5d0532bca5237d7a8f16ec624d4d98904dd1", 63_221_984, "MIT", "tts"),
    ModelFile(f"piper/{PIPER_VOICE}.onnx.json",
              _hf(PIPER_REPO, PIPER_REVISION, f"en/en_GB/alan/medium/{PIPER_VOICE}.onnx.json"),
              "7031e69a78c5341023de991664157704abc5c2e1e8068cdf0e91c7338fcfe685", 6_251, "MIT", "tts"),
)

#: What each file is for (see ModelFile.part).
PARTS = ("wake", "vad", "stt", "tts")


class ModelError(RuntimeError):
    pass


def models_dir() -> Path:
    return jarvis_home() / "models" / "voice"


@dataclass(frozen=True, slots=True)
class VoiceModelPaths:
    """Where each engine finds its files (all local)."""

    root: Path

    @property
    def melspectrogram(self) -> Path:
        return self.root / "openwakeword" / "melspectrogram.onnx"

    @property
    def embedding(self) -> Path:
        return self.root / "openwakeword" / "embedding_model.onnx"

    @property
    def wake_word(self) -> Path:
        return self.root / "openwakeword" / "hey_jarvis_v0.1.onnx"

    @property
    def vad(self) -> Path:
        return self.root / "silero" / "silero_vad.onnx"

    @property
    def whisper(self) -> Path:
        return self.root / "whisper-small.en"

    @property
    def piper(self) -> Path:
        return self.root / "piper" / f"{PIPER_VOICE}.onnx"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def missing(root: Path | None = None, parts: Iterable[str] = PARTS, *, verify: bool = False) -> list[ModelFile]:
    """The manifest files not (correctly) present. Checks sizes; `verify` also checks hashes (slower)."""
    root = root or models_dir()
    wanted = set(parts)
    result = []
    for item in MANIFEST:
        if item.part not in wanted:
            continue
        path = root / item.path
        if not path.is_file() or path.stat().st_size != item.size:
            result.append(item)
        elif verify and sha256_of(path) != item.sha256:
            result.append(item)
    return result


def total_size(items: Iterable[ModelFile] = MANIFEST) -> int:
    return sum(item.size for item in items)


Progress = Callable[[ModelFile, int], None]


def download_file(item: ModelFile, root: Path, client: Any) -> Path:
    """Stream one file to a temporary name, check its size and SHA-256, then move it into place."""
    dest = root / item.path
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}-", suffix=".part", dir=dest.parent)
    tmp = Path(tmp_name)
    try:
        received = 0
        with os.fdopen(fd, "wb") as out, client.stream("GET", item.url, follow_redirects=True) as response:
            if response.status_code != 200:
                raise ModelError(f"{item.path}: the server answered HTTP {response.status_code}.")
            for chunk in response.iter_bytes(_CHUNK):
                received += len(chunk)
                if received > item.size:
                    raise ModelError(f"{item.path}: larger than the pinned {item.size:,} bytes; stopped.")
                digest.update(chunk)
                out.write(chunk)
        if received != item.size:
            raise ModelError(f"{item.path}: got {received:,} bytes, expected {item.size:,}.")
        actual = digest.hexdigest()
        if actual != item.sha256:
            raise ModelError(f"{item.path}: SHA-256 is {actual}, not the pinned {item.sha256}.")
        os.replace(tmp, dest)
        return dest
    finally:
        tmp.unlink(missing_ok=True)


def download_models(root: Path | None = None, client: Any = None,
                    on_file: Callable[[ModelFile], None] | None = None) -> list[Path]:
    """Download every missing file (hash-checked). Raises ModelError naming the file that failed."""
    root = root or models_dir()
    todo = missing(root, verify=True)
    if not todo:
        return []
    own_client = client is None
    if own_client:
        import httpx

        client = httpx.Client(timeout=httpx.Timeout(60.0, connect=20.0))
    try:
        done = []
        for item in todo:
            if on_file is not None:
                on_file(item)
            done.append(download_file(item, root, client))
        return done
    finally:
        if own_client:
            client.close()


def host_of(url: str) -> str:
    return urlparse(url).hostname or ""
