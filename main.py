"""Compatibility shim: `python main.py` still starts the engine service.

Prefer `jarvis serve` (or `uv run jarvis serve`). Kept so existing scripts and docs keep working.
"""

from jarvis.service.app import app  # noqa: F401  (uvicorn main:app)

if __name__ == "__main__":
    from jarvis.cli import main

    main(["serve", "--reload"])
