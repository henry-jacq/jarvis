# Jarvis — guidance for Claude Code

One codebase, one environment, one test suite, one package (`jarvis`) and one command (`jarvis`):

- **`jarvis/kernel/`**: shared foundations: configuration, database, typed events and the event bus. No Qt, no domain logic.
- **`jarvis/engine/`**: the runtime engine, grouped by capability: `agents/`, `workflows/`, `llm/`, `tools/`, `policy/`, `memory/`, `jobs/`, `conversations/`, `projects/`, `settings/`, plus `models/` (ORM) and `schemas/` (DTOs).
- **`jarvis/engine/facade.py`**: `Jarvis`, the one API surfaces use. REST routers, MCP tools and CLI commands call only the facade (never services, executors or `db.query`); add a facade method when a surface needs something new. Domain events (`jarvis/engine/domain_events.py`) are published on the engine bus after each commit.
- **`jarvis/service/`**: the engine service (FastAPI REST API with an embedded worker and scheduler). **`jarvis/mcp/`**: the MCP server for Claude Desktop. **`jarvis/cli/`**: the `jarvis` command.
- **`jarvis/desktop/`**: the Jarvis desktop app (HUD named Holodesk): PySide6/QML holographic HUD; later webcam gestures, offline voice, a crisp Jarvis persona, connectors and a Windows installer.
- **`main.py`, `mcp_server.py`**: compatibility shims for `jarvis serve` and `jarvis mcp`; don't add code there.
- **`tests/`**: mirrors the package (`kernel/`, `engine/`, `service/`, `mcp/`, `desktop/`, `test_cli.py`).
- **`docs/`**: `ARCHITECTURE.md` (target architecture), `docs/changes/` (change summaries) and `docs/holodesk/` (Holodesk brief, decisions, plan).

**Architecture upgrade:** the owner chose to unify Holodesk and the engine (one engine service, Pydantic AI under the provider registry, SQLite by default). The plan is `docs/ARCHITECTURE.md`, **approved 2026-12-19, all six migration steps done 2026-12-19** (see `docs/changes/2026-12-19-unified-architecture.md`). **Jarvis** is the main name everywhere (desktop app included); Holodesk appears only as subtext.

The owner wants a single codebase: do not split parts of it into sub-projects with their own `pyproject.toml`, lockfile, virtualenv or test suite.

## Commands
- `uv sync`: create `.venv` (Python 3.12) with every locked dependency. The old pip `venv/` (Python 3.11) and `requirements.txt` are gone; don't recreate them.
- `uv run pytest`: all tests. Qt tests use the offscreen platform; no test needs a camera, mic, network or MySQL. `tests/conftest.py` points `JARVIS_HOME` at a temp folder and swaps in an in-memory keyring, so tests never touch real user data or credentials.
- `uv run jarvis serve`: the engine service (REST API at http://localhost:8000/docs, live events at `/api/v1/events`). It binds 127.0.0.1, runs one instance per user (lock in `JARVIS_HOME`), and every API route needs the service token from the keyring (`uv run jarvis token`). `uv run jarvis status` checks it. Other processes talk to it through `jarvis.client` (`JarvisClient`, `ensure_service`). `uv run jarvis mcp`: the MCP server for Claude Desktop.
- `uv run jarvis desktop`: the desktop HUD, a client of the engine service (starts it if needed). `--demo` uses offline mock data; `--benchmark 20` measures frame rate offline and exits; `--voice` (or V) turns on offline voice ("hey Jarvis" wake word, faster-whisper, Piper replies), whose models come only from `--get-voice-models` (555 MB, pinned SHA-256s); `--help` for the rest.
- Tools declare an `effect` (`none`, `spend`, `message`, `irreversible`); anything but `none` always needs approval, flagged on-screen only, and only a ConfirmToken minted for the desktop's confirmation sheet can approve it (`jarvis/engine/policy/confirm.py`).
- `uv run jarvis db init` / `jarvis db upgrade` / `jarvis db seed`: create the database / apply migrations / load demo data. After changing ORM models, generate a migration with `uv run jarvis db revision -m "..."` and review it; a test fails if models and migrations drift.
- `uv run jarvis ask "..."`: ask the assistant (starts the service if needed); prints the reply as it streams, then the outcome. Settings (env or `jarvis.toml`):
  - `ASSISTANT_PROVIDER` (gemini), `ASSISTANT_MODEL` (provider default; gemini-2.5-flash) and `ASSISTANT_FALLBACK_PROVIDER` (ollama).
  - `ASSISTANT_MONTHLY_CAP_INR`: 1000 by default; 0 or empty turns it off.
  - `LLM_PRICES_INR`: rupees per million tokens, by provider or `provider:model`.
  - Persona text: `jarvis/config/persona/jarvis.toml` (override: `JARVIS_HOME/persona.toml`).
  - Real-model intent suite: `uv run pytest -m live_llm`.
- `uv run jarvis secrets set|list|import|delete`: API keys in the OS keyring. Read secrets with `jarvis.kernel.secrets.get_secret`, never from `Settings` or `os.environ`.
- `uv run jarvis connectors list|run <action> key=value`: list connectors or run one action. A new connector goes in `jarvis/engine/connectors/<name>/` and in `BUILTIN` (`registry.py`). It touches the outside world only through its `ConnectorContext`, so tests can replace it.
- `uv run jarvis worker`, `uv run jarvis admin ...`.
- User data lives in `JARVIS_HOME` (default `%LOCALAPPDATA%\Jarvis`): `jarvis.db` (SQLite, the default), `jarvis.toml`, `desktop.json`. MySQL is opt-in via `DATABASE_URL`.
- `uv run python scripts/build_shaders.py`: recompile `jarvis/desktop/ui/shaders/*.frag` to `.qsb` after editing a shader.
- Add dependencies with `uv add <pkg>` (or `uv add --dev`), never by hand-editing the lockfile.

## Desktop assistant (Holodesk)

Read these before changing anything in `jarvis/desktop/` or the assistant features:
- `docs/holodesk/BRIEF.md`: the owner's original brief (verbatim).
- `docs/holodesk/DECISIONS.md`: owner decisions and current status. Overrides the brief.
- `docs/holodesk/PLAN.md`: the full implementation plan (stack, architecture, data flow, roadmap, risks, open questions).

### Working rules
- **Plan first.** Do not write production code for a phase until the owner approves the plan for it. Current status: plan approved 2026-12-18; Phase 1 (UI shell only) built 2026-12-19 and awaiting the owner's review. The architecture upgrade in `docs/ARCHITECTURE.md` is done. Phase 2 (gestures) plan `docs/holodesk/PHASE2.md` approved 2026-12-19; code done, webcam steps 3 and 4 **deferred until the owner's webcam is fixed** (return to them then). Phase 3 (voice and LLM core) plan `docs/holodesk/PHASE3.md` approved 2026-12-21; code done, with the mic session and the Ollama fallback check pending on the owner. Phase 4 (connectors) plan `docs/holodesk/PHASE4.md` approved 2026-12-22; code for steps 1 to 5 done, with step 6 (Google setup and the live checklist in PHASE4.md) pending on the owner; ask before Phase 5.
- Build one phase at a time; each phase must end runnable and demo-able, with the exit criteria in PLAN.md.
- Primary target: Windows 11. Python 3.12, `uv` with a hashed lockfile.
- Desktop code (UI, gesture/voice/keyboard input, themes) lives in `jarvis/desktop/`; connectors, jobs, LLM and memory belong in `jarvis/engine/`; shared events and the bus in `jarvis/kernel/`. Each layer testable alone.
- How the desktop app and the engine join is set by `docs/ARCHITECTURE.md`.
- Everything talks through the typed event bus. Gesture, voice and keyboard emit the same `InputEvent`s; gesture is never a dependency.
- Theme is token-driven (`jarvis/desktop/config/themes/jarvis-blue.toml`): blue accent, dark glassy panels, glow, scan lines, particles, 60 fps. No hard-coded colours in QML.
- Persona lives in `jarvis/config/persona/jarvis.toml`, never hard-coded: crisp, dry, concise, confirms before acting, reports outcomes in one line.
- Never run Python on Qt's render thread (no `DirectConnection` to render-thread signals such as `frameSwapped`, no Python Qt message handler): it deadlocks when the GUI thread holds the GIL while waiting on the renderer.

### Hard rules
- Any action that spends money, sends a message or cannot be undone needs explicit on-screen confirmation (a `ConfirmToken` only the UI confirmation sheet can mint).
- Never store payment details; never auto-complete a payment. Checkout ends in a hand-off.
- No secrets in code or plaintext files; API keys live in the OS keyring.
- No silent network calls: each connector's manifest lists the only hosts it may reach.
- Do not use LiteLLM (compromised on PyPI twice in 2026). Use Pydantic AI.
- Swiggy and Zomato are out of scope. Rapido, redBus and Zepto are hand-offs only; no browser automation unless the owner opts in per connector.
