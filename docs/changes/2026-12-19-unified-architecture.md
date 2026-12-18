# Unified architecture: progress

**Date:** 2026-12-19

The owner approved the unified architecture in `docs/ARCHITECTURE.md`: one Jarvis product, one engine service, and the desktop HUD, REST API, MCP server and CLI as its clients. Jarvis is the main name everywhere, desktop app included; Holodesk appears only as subtext. This file records each migration step as it lands.

## Step 1: one package

`app/` and `holodesk/` are now one package, `jarvis`, with one command, `jarvis`. Files were moved with `git mv`, so history follows them. No behaviour changed.

| Before | After |
|---|---|
| `app/core/config.py`, `app/core/db.py` | `jarvis/kernel/config.py`, `jarvis/kernel/db.py` |
| `holodesk/core/events.py`, `holodesk/core/bus.py` | `jarvis/kernel/events.py`, `jarvis/kernel/bus.py` |
| `app/models`, `app/schemas` | `jarvis/engine/models`, `jarvis/engine/schemas` |
| `app/runtime/llm` | `jarvis/engine/llm` |
| agent service, context builder, executor, directives | `jarvis/engine/agents/` |
| workflow service, compiler, executor, safe_eval | `jarvis/engine/workflows/` |
| tool registry, built-in tools | `jarvis/engine/tools/` |
| permission engine | `jarvis/engine/policy/` |
| memory manager | `jarvis/engine/memory/` |
| job manager, queue, scheduler, worker manager, worker | `jarvis/engine/jobs/` |
| conversation, project, settings services | `jarvis/engine/conversations/`, `projects/`, `settings/` |
| `app/api`, `main.py` | `jarvis/service/api`, `jarvis/service/app.py` |
| `mcp_server.py` | `jarvis/mcp/server.py` |
| `scripts/init_db.py`, `seed_demo.py`, `admin_cli.py` | `jarvis/engine/bootstrap.py`, `jarvis/engine/demo_seed.py`, `jarvis/cli/admin.py` |
| `holodesk/` (app, config, input, ui) | `jarvis/desktop/` |
| `tests/test_*.py`, `tests/holodesk/` | `tests/engine/`, `tests/kernel/`, `tests/desktop/` |

**One command**, `jarvis` (also `python -m jarvis`):

| Command | Replaces |
|---|---|
| `jarvis serve [--host --port --reload]` | `python main.py` |
| `jarvis desktop [...]` | `holodesk` |
| `jarvis mcp` | `python mcp_server.py` |
| `jarvis worker [--worker-id ...]` | `python -m app.runtime.worker` |
| `jarvis db init`, `jarvis db seed` | `scripts/init_db.py`, `scripts/seed_demo.py` |
| `jarvis admin ...` | `scripts/admin_cli.py` |

**Kept for compatibility:** `main.py` and `mcp_server.py` are now small shims, so `python main.py` and Claude Desktop configs that run `mcp_server.py` keep working. The recommended Claude Desktop entry is now `.venv\Scripts\jarvis.exe` with args `["mcp"]`.

**Fixes the move needed:**
- The worker, the worker manager and the MCP server worked out the repo root from their own folder depth. They now use the kernel's `BASE_DIR` or the new depth, and spawned workers run `python -m jarvis.engine.jobs.worker`.
- The worker, admin CLI and seed modules now expose `main(argv)` functions instead of script-only `__main__` blocks.

**Tests:**
- Eight new tests cover CLI dispatch, the service routes and the `main.py` shim, and the MCP tool set (38 tools) and unknown-tool handling.
- 194 tests pass.
- Checked by hand:
  - both MCP launch paths (`mcp_server.py` and `jarvis mcp`) answer `initialize` and list 38 tools over stdio;
  - `jarvis serve` starts on a scratch SQLite database and serves `/` and `/api/v1/llm/providers`;
  - `jarvis desktop --benchmark 3` runs at about 141 fps on the Intel UHD graphics.

## Naming: Jarvis first, Holodesk as subtext

The desktop app now carries the Jarvis name everywhere; Holodesk survives only as subtext.

- **HUD header:** **JARVIS**, with a small "HOLODESK · Standing by" (or "Listening…") line beneath it. The window title is "Jarvis".
- **Command and version:** `jarvis desktop`; `--version` prints `jarvis <version>`. The desktop shares the package version.
- **Themes:** `jarvis-blue` (default) and `jarvis-ember`. Settings that still say `holodesk-blue` or `holodesk-ember` load as the Jarvis themes.
- **Settings file:** desktop settings live in `%LOCALAPPDATA%\Jarvis\desktop.json`, ready for the shared app-data folder in step 2. On first start, settings from `%LOCALAPPDATA%\Holodesk\settings.json` are copied over once (never moved, never overwriting newer ones). `JARVIS_CONFIG_DIR` replaces `HOLODESK_CONFIG_DIR`.
- **Internal names:** the QML module is `Jarvis` and the app class is `DesktopApp`. The demo notice reads "Jarvis online. Demo data only."
- **Tests:** four new tests cover the header and window titles, legacy theme ids, legacy settings adoption and the version string. 198 tests pass.

## Step 2: kernel

The kernel now owns configuration, the database, secrets and the event bus for every part of Jarvis.

**One app-data folder.** Everything that belongs to the user lives in `JARVIS_HOME`, by default `%LOCALAPPDATA%\Jarvis`:
- `jarvis.db`: the database;
- `jarvis.toml`: optional user settings;
- `desktop.json`: the HUD settings (this replaces `JARVIS_CONFIG_DIR`).

**One Settings.** `jarvis.kernel.config.Settings` reads, highest priority first:
1. environment variables;
2. the repo's `.env` (development);
3. `jarvis.toml`;
4. defaults.

API keys are no longer settings fields.

**SQLite by default.** With no `DATABASE_URL`, the engine uses `jarvis.db` in the app-data folder. Every connection turns on WAL, foreign keys, `synchronous=NORMAL` and a 30-second busy timeout, so the API, the scheduler and the worker processes can share one file. MySQL still works when `DATABASE_URL` names it.

**Migrations.**
- Alembic manages the schema. The environment lives inside the package (`jarvis/engine/migrations/`), so an installed copy can migrate itself.
- The baseline (`0001`) creates all 32 tables.
- The service, `jarvis db init`, `jarvis db upgrade` and `jarvis db seed` all call `prepare_database()`. If a database already has the tables from the old `create_all` but no migration history, any missing tables are created, it is stamped at the baseline and then upgraded. Existing data is never touched.
- A test fails if the models drift from the migrations; `jarvis db revision -m "..."` generates the next one.

**Secrets.** `jarvis.kernel.secrets.get_secret(name)` checks three places in order:
1. the OS keyring (Windows Credential Manager, service `jarvis`);
2. a real environment variable;
3. `.env`, with a one-time warning (the value is never logged).

The LLM registry reads every provider key this way. New commands:

| Command | Does |
|---|---|
| `jarvis secrets set NAME` | prompts for the value, or reads it from stdin |
| `jarvis secrets list` | names and sources only, never values |
| `jarvis secrets import` | moves `*_API_KEY`, `*_TOKEN`, `*_SECRET` and `*_PASSWORD` entries from `.env` into the keyring and removes those lines, keeping everything else |
| `jarvis secrets delete NAME` | removes a key from the keyring |

**Bus.** `EventBus.attach_loop()` and `emit_threadsafe()` let synchronous engine code in worker threads publish onto the loop that runs the bus; step 3 uses this for domain events. `drain()` no longer spins forever once every pending event has been delivered (it awaited finished tasks without yielding, so their clean-up callbacks never ran).

**Removed.**
- The MCP server and the worker called `load_dotenv()` at import, which copied every `.env` entry, keys included, into the process environment and into every child process.
- `.env.example` no longer lists empty API-key lines or a default MySQL URL.
- The README's Claude Desktop config no longer passes a MySQL URL.

**Behaviour changes to know about:**
- A fresh checkout with no `.env` now runs on SQLite with no setup. A `.env` that sets `DATABASE_URL` to MySQL keeps using MySQL. This repo's own `.env` does that, so it stays on MySQL until that line is removed or commented out.
- Tests run against a temporary `JARVIS_HOME` and an in-memory keyring (`tests/conftest.py`), so they never touch real data or credentials.

**Tests:** 14 new tests cover configuration sources and the app-data folder, SQLite pragmas, keyring-first lookup, `.env` import, the migrations (they match the models, are idempotent and adopt an old database without losing rows), thread-safe publishing, and the `db upgrade` and `secrets` commands. 212 tests pass.

Checked by hand against a scratch home:
- `jarvis db upgrade` twice, then `jarvis db seed`: revision `0001`, WAL on, 33 tables with three demo agents.
- `jarvis serve` on the default SQLite starts cleanly and serves `/` and `/api/v1/agents/`.
- `jarvis secrets list` uses the Windows Credential Manager backend.
- `jarvis desktop --benchmark 3` still meets 60 fps.
