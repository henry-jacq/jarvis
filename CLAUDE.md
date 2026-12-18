# Jarvis — guidance for Claude Code

One codebase, one environment, one test suite:

- **`app/`, `main.py`, `mcp_server.py`, `scripts/`**: the agent runtime and control plane (FastAPI + SQLAlchemy/MySQL), exposed to Claude Desktop over MCP. See `README.md`.
- **`holodesk/`**: Holodesk, the Jarvis-style desktop assistant: holographic HUD (PySide6/QML), webcam hand gestures, offline voice, a provider-agnostic LLM core with a crisp Jarvis persona, connectors for everyday apps, an async job engine, and a Windows installer.
- **`tests/`**: backend tests at the top level, Holodesk tests in `tests/holodesk/`.
- **`docs/`**: `ARCHITECTURE.md` (target architecture), `docs/changes/` (change summaries) and `docs/holodesk/` (Holodesk brief, decisions, plan).

**Architecture upgrade:** the owner chose to unify Holodesk and the engine (one engine service, Pydantic AI under the provider registry, SQLite by default). The plan is `docs/ARCHITECTURE.md`, **approved 2026-12-19**; work through its migration steps in order, one commit each, tests green. **Jarvis** is the main name everywhere (desktop app included); Holodesk appears only as subtext.

The owner wants a single codebase: do not split parts of it into sub-projects with their own `pyproject.toml`, lockfile, virtualenv or test suite.

## Commands
- `uv sync`: create `.venv` (Python 3.12) with every locked dependency. The old pip `venv/` (Python 3.11) and `requirements.txt` are gone; don't recreate them.
- `uv run pytest`: all tests. Qt tests use the offscreen platform; no test needs a camera, mic, network or MySQL.
- `uv run python main.py`: API server. `uv run python mcp_server.py`: MCP server for Claude Desktop.
- `uv run holodesk`: the desktop HUD (`--help` for flags; `--benchmark 20` measures frame rate and exits).
- `uv run python scripts/build_shaders.py`: recompile `holodesk/ui/shaders/*.frag` to `.qsb` after editing a shader.
- Add dependencies with `uv add <pkg>` (or `uv add --dev`), never by hand-editing the lockfile.

## Holodesk

Read these before changing anything in `holodesk/`:
- `docs/holodesk/BRIEF.md`: the owner's original brief (verbatim).
- `docs/holodesk/DECISIONS.md`: owner decisions and current status. Overrides the brief.
- `docs/holodesk/PLAN.md`: the full implementation plan (stack, architecture, data flow, roadmap, risks, open questions).

### Working rules
- **Plan first.** Do not write production code for a phase until the owner approves the plan for it. Current status: plan approved 2026-12-18; Phase 1 (UI shell only) built 2026-12-19 and awaiting the owner's review. The architecture upgrade in `docs/ARCHITECTURE.md` (approved) comes before Phase 2. Ask before starting Phase 2.
- Build one phase at a time; each phase must end runnable and demo-able, with the exit criteria in PLAN.md.
- Primary target: Windows 11. Python 3.12, `uv` with a hashed lockfile.
- Modular monolith under `holodesk/`: `ui/`, `input/`, `core/`, `connectors/`, `jobs/`, `config/`. Each layer testable alone.
- How the desktop app and the engine join is set by `docs/ARCHITECTURE.md`.
- Everything talks through the typed event bus. Gesture, voice and keyboard emit the same `InputEvent`s; gesture is never a dependency.
- Theme is token-driven (`holodesk/config/themes/holodesk-blue.toml`): blue accent, dark glassy panels, glow, scan lines, particles, 60 fps. No hard-coded colours in QML.
- Persona lives in `holodesk/config/persona/jarvis.toml`, never hard-coded: crisp, dry, concise, confirms before acting, reports outcomes in one line.
- Never run Python on Qt's render thread (no `DirectConnection` to render-thread signals such as `frameSwapped`, no Python Qt message handler): it deadlocks when the GUI thread holds the GIL while waiting on the renderer.

### Hard rules
- Any action that spends money, sends a message or cannot be undone needs explicit on-screen confirmation (a `ConfirmToken` only the UI confirmation sheet can mint).
- Never store payment details; never auto-complete a payment. Checkout ends in a hand-off.
- No secrets in code or plaintext files; API keys live in the OS keyring.
- No silent network calls: each connector's manifest lists the only hosts it may reach.
- Do not use LiteLLM (compromised on PyPI twice in 2026). Use Pydantic AI.
- Swiggy and Zomato are out of scope. Rapido, redBus and Zepto are hand-offs only; no browser automation unless the owner opts in per connector.
