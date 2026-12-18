"""Compile jarvis/desktop/ui/shaders/*.frag to .qsb with PySide6's qsb tool.

Run after editing a shader:  uv run python scripts/build_shaders.py
The .qsb files are committed so running the app needs no shader tools.
manifest.json records each source's hash; a test fails if a .qsb is stale.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

import PySide6

SHADERS = Path(__file__).resolve().parents[1] / "jarvis" / "desktop" / "ui" / "shaders"
TARGETS = ["--glsl", "100 es,120,150", "--hlsl", "50", "--msl", "12"]


def qsb_tool() -> str:
    for candidate in (shutil.which("pyside6-qsb"), Path(PySide6.__file__).parent / "qsb.exe",
                      Path(PySide6.__file__).parent / "qsb"):
        if candidate and Path(candidate).exists():
            return str(candidate)
    sys.exit("qsb not found; run `uv sync` first")


def source_hash(path: Path) -> str:
    # Normalise line endings so a checkout with CRLF hashes the same as LF.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def main() -> int:
    tool = qsb_tool()
    manifest: dict[str, str] = {}
    for src in sorted(SHADERS.glob("*.frag")):
        out = src.with_suffix(".frag.qsb")
        result = subprocess.run([tool, *TARGETS, "-o", str(out), str(src)], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if result.returncode != 0:
            print(f"failed to compile {src.name}:", result.stdout, result.stderr, sep="\n", file=sys.stderr)
            return 1
        manifest[src.name] = source_hash(src)
        print(f"compiled {src.name} -> {out.name}")
    (SHADERS / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
