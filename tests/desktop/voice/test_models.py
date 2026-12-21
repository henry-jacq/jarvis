"""The voice model manifest is pinned, and downloads are hash-checked and atomic (no network: a mock transport)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import httpx
import pytest

from jarvis.desktop.voice.models import (
    ALLOWED_HOSTS,
    MANIFEST,
    PARTS,
    ModelError,
    ModelFile,
    download_file,
    download_models,
    host_of,
    missing,
    total_size,
)

SHA = re.compile(r"[0-9a-f]{64}")
REVISION = re.compile(r"/resolve/[0-9a-f]{40}/|/releases/download/v[0-9.]+/|/v[0-9.]+/src/")


def test_every_file_is_pinned_https_and_on_an_allowed_host() -> None:
    assert MANIFEST
    for item in MANIFEST:
        assert SHA.fullmatch(item.sha256), item.path
        assert item.size > 0, item.path
        assert item.url.startswith("https://"), item.path
        assert host_of(item.url) in ALLOWED_HOSTS, item.path
        assert REVISION.search(item.url), f"{item.path} must name a tag or commit, not a moving branch"
        assert "/main/" not in item.url and "latest" not in item.url, item.path
        assert item.part in PARTS and item.licence, item.path
    assert len({item.path for item in MANIFEST}) == len(MANIFEST)


def test_the_manifest_covers_every_engine() -> None:
    names = {item.path for item in MANIFEST}
    assert {"openwakeword/hey_jarvis_v0.1.onnx", "openwakeword/melspectrogram.onnx",
            "openwakeword/embedding_model.onnx", "silero/silero_vad.onnx", "whisper-small.en/model.bin",
            "piper/en_GB-alan-medium.onnx", "piper/en_GB-alan-medium.onnx.json"} <= names
    assert 500e6 < total_size() < 700e6


def _item(body: bytes, path: str = "wake/test.onnx") -> ModelFile:
    return ModelFile(path, "https://github.com/x/y/releases/download/v1/test.onnx",
                     hashlib.sha256(body).hexdigest(), len(body), "MIT", "wake")


def _client(body: bytes, status: int = 200) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(lambda _r: httpx.Response(status, content=body)))


def test_a_good_download_lands_in_place(tmp_path: Path) -> None:
    body = b"model bytes" * 100
    path = download_file(_item(body), tmp_path, _client(body))
    assert path.read_bytes() == body
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize(("served", "status", "message"), [
    (b"tampered!!" * 110, 200, "SHA-256"),
    (b"short", 200, "expected"),
    (b"x" * 5000, 200, "larger than"),
    (b"", 404, "HTTP 404"),
])
def test_a_bad_download_names_the_file_and_leaves_nothing(tmp_path: Path, served: bytes, status: int,
                                                          message: str) -> None:
    item = _item(b"model bytes" * 100, "wake/broken.onnx")
    with pytest.raises(ModelError, match=message) as info:
        download_file(item, tmp_path, _client(served, status))
    assert "wake/broken.onnx" in str(info.value)
    assert not (tmp_path / item.path).exists()
    assert not list(tmp_path.rglob("*.part"))


def test_missing_checks_size_and_optionally_hash(tmp_path: Path) -> None:
    first = MANIFEST[0]
    assert first in missing(tmp_path)
    target = tmp_path / first.path
    target.parent.mkdir(parents=True)
    target.write_bytes(b"\0" * first.size)  # right size, wrong content
    assert first not in missing(tmp_path)
    assert first in missing(tmp_path, verify=True)


def test_download_models_fetches_only_what_is_missing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    good = _item(b"alpha" * 10, "wake/a.onnx")
    other = _item(b"beta" * 10, "wake/b.onnx")
    monkeypatch.setattr("jarvis.desktop.voice.models.MANIFEST", (good, other))
    (tmp_path / "wake").mkdir()
    (tmp_path / good.path).write_bytes(b"alpha" * 10)
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(200, content=b"beta" * 10)

    done = download_models(tmp_path, httpx.Client(transport=httpx.MockTransport(handler)))
    assert done == [tmp_path / other.path] and len(asked) == 1
    assert download_models(tmp_path, httpx.Client(transport=httpx.MockTransport(handler))) == []
