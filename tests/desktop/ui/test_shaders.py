"""Compiled shaders must match their sources (run scripts/build_shaders.py after editing)."""

import hashlib
import json
from pathlib import Path

import jarvis.desktop

SHADERS = Path(jarvis.desktop.__file__).resolve().parent / "ui" / "shaders"


def test_every_shader_is_compiled_and_current() -> None:
    manifest = json.loads((SHADERS / "manifest.json").read_text(encoding="utf-8"))
    sources = sorted(SHADERS.glob("*.frag"))
    assert sources, "no shaders found"
    for src in sources:
        assert src.with_suffix(".frag.qsb").exists(), f"{src.name} has no .qsb; run scripts/build_shaders.py"
        digest = hashlib.sha256(src.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        assert manifest.get(src.name) == digest, f"{src.name}.qsb is stale; run scripts/build_shaders.py"


def test_glsl_avoids_reserved_words() -> None:
    # `active` broke the first orb shader; these are reserved in GLSL 4.40.
    reserved = {"active", "input", "output", "filter", "common", "partition"}
    for src in SHADERS.glob("*.frag"):
        code = "\n".join(line.split("//", 1)[0] for line in src.read_text(encoding="utf-8").splitlines())
        words = set(code.replace("(", " ").replace(";", " ").replace(",", " ").split())
        assert not words & reserved, f"{src.name} uses {sorted(words & reserved)}"
