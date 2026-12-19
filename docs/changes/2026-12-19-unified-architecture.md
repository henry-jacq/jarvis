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

## Step 3: facade and domain events

**The facade.** `jarvis.engine.facade.Jarvis` is now the application's one API, with about 60 operations:
- agents, executions, workflows and approvals;
- projects, conversations, schedules and memory;
- jobs and the queue;
- settings, tools, audit and LLM providers;
- system status and workers.

Each `Jarvis` wraps one database session. REST gets one per request through `jarvis.service.deps.get_jarvis`, and scripts and MCP tools use `with Jarvis.open() as jarvis:`. A missing record raises `NotFound`; invalid input still raises `ValueError`.

**Surfaces are adapters.**
- Every REST router calls only the facade; no router builds a service, runs an executor or queries the database. Paths, request and response models and status codes are unchanged.
- One app-wide handler turns `NotFound` into a 404. The detail now names the record, for example `Agent 'abc' not found.` instead of `Agent not found.`
- The MCP server's 38 tools call only the facade too, and their JSON output is unchanged.

**Domain events.** New kernel events, alongside the existing HUD-shared `JobUpdate` and `ConnectorStatus`:
- `ExecutionUpdated`, `ApprovalRequested`, `ApprovalResolved`, `ScheduleFired` and `MemoryChanged`;
- engine jobs publish the same `JobUpdate` the HUD's Jobs panel already understands.

`jarvis/engine/domain_events.py` builds these from the rows the engine already writes:
- **Built in `after_flush`**, while attribute history still shows what changed. Every write path publishes without the executors knowing.
- **Published in `after_commit`** on the engine bus, with the thread-safe emit. A rolled-back transaction publishes nothing.
- **Coalesced:** only the latest status per job and execution in one commit, every execution step, and one memory count per scope (decay can touch many rows).

The service attaches its event loop to the engine bus at start-up. Processes with no loop attached (`jarvis db seed`, the stdio MCP server, spawned workers) drop events quietly; step 4 streams them to clients.

**Tests:**
- 8 new tests cover the job lifecycle and execution steps as events, memory counts, nothing published after a rollback, quiet dropping without a loop, `NotFound`, and the REST endpoints end to end against a temporary SQLite database (agents, 404s, running a task with the mock provider, jobs, projects, settings, memory, LLM, queue and audit).
- 9 more tests run the MCP tools against a temporary database. A side-by-side run of the old and new MCP server on the same seeded database gave identical output for 25 calls.
- 229 tests pass.

## Step 4: engine service

`jarvis serve` is now the one engine host that every other part of Jarvis can talk to, safely and live.

**Live events.** `/api/v1/events` is a WebSocket that streams the engine bus:
- Each message is `{"type": <event class>, "data": <fields>}`. `event_to_json` and `event_from_json` in `jarvis.kernel.events` encode and decode them, and only event types defined in that module decode.
- `?after=<event id>` first replays the bus history after that event (the whole history if the id is missing or unknown), then streams live. Subscribing and taking the snapshot happen without an await in between, so nothing is missed or sent twice.
- Each client has a bounded queue (1,000 events). A client that falls that far behind is closed with code 1013 instead of slowing the bus.

**Localhost and a token.**
- The service binds to `127.0.0.1` by default.
- Every API route except `/`, `/health` and the docs needs `Authorization: Bearer <token>`. The WebSocket also accepts `?token=` and refuses a bad token with code 1008.
- The token is created on first start with `secrets.token_urlsafe(32)` and kept in the OS keyring as `SERVICE_TOKEN`. `JARVIS_SERVICE_TOKEN` overrides it for CI, and the comparison is constant-time.
- `jarvis token` prints it for curl and other HTTP clients: ``curl -H "Authorization: Bearer $(uv run jarvis token)" http://localhost:8000/api/v1/agents``.

**One instance per user.**
- `jarvis serve` takes an OS lock on `JARVIS_HOME\service.lock` (msvcrt on Windows, fcntl elsewhere) and writes `{pid, host, port}` to `service.json`.
- A second `jarvis serve` prints `Jarvis service is already running (pid … on host:port).` and exits with code 1.
- If the service is killed, the OS releases the lock. A leftover `service.json` is then ignored, because readers check that the lock is actually held.
- Binding a non-loopback host prints a one-line note.

**`jarvis.client`.**
- `JarvisClient` is a typed client over httpx that returns the engine's own Pydantic schemas. It finds the service through `service.json` (or the HOST and PORT settings) and the token through the keyring.
- `client.events(after=...)` is an async iterator of typed kernel events. It reconnects with exponential backoff from the last event it received and raises `Unauthorized` if the token is refused.
- `ensure_service()` starts `jarvis serve` in the background if `/health` doesn't answer: no console window on Windows, output to `JARVIS_HOME\logs\service.log`.
- `jarvis status` reports health and counts through the client; it is backed by the new `/api/v1/status` route (`Jarvis.status()`).

**Behaviour changes to know about:**
- **REST needs the token.** Scripts and tools that called the API without it now get 401. The MCP server is not affected yet: it still calls the facade in-process until step 5.
- **This repo's `.env` sets `HOST=0.0.0.0`,** which overrides the new default. The service therefore still listens on every interface, now behind the token, and `jarvis serve` prints a note. Remove the line, or set `HOST=127.0.0.1`, for localhost only. `.env.example` now says `127.0.0.1`.
- **The interactive `/docs` page doesn't send the token,** so authenticated calls from it fail; use curl or the client.
- **Out-of-process workers don't stream their events.** Workers started with `jarvis worker`, or spawned by the MCP server, run in other processes, so their events don't reach the stream; the embedded worker's events do. Their rows are still recorded as before.
- **`JobUpdate` can repeat.** A job commits several times while it runs, so a client may see the same state more than once; treat it as idempotent.

**Tests:** 16 new tests cover:
- auth (401 without the token or with a wrong one; `/health` open), and the token being generated once and kept in the keyring;
- the event codec, including rejecting unknown types;
- the WebSocket: a refused token, replay after a cursor, and live delivery of a `JobUpdate` after a commit;
- the lock, including a leftover `service.json`;
- the client against a real service on a loopback port: typed calls, 401 and 404 errors, an unreachable service, the event stream with its cursor and a refused token;
- `ensure_service` with the spawn faked;
- `jarvis serve` refusing a second instance, `jarvis status` and `jarvis token`.

245 tests pass.

Checked by hand against a scratch home on port 8766:
- `/health` answers without a token; `/api/v1/agents` gives 401 without the token and 200 with it.
- `service.json` holds only the pid, host and port.
- A second `jarvis serve` exits with code 1 and the one-line message.
- A `JarvisClient.events()` stream received `JobUpdate` (queued, then running) after a job was submitted over REST.
- The log showed no errors.

## Step 6: LLM on Pydantic AI

Built in parallel with steps 3 to 5, on its own branch from step 2, then merged.

Every LLM provider now runs on Pydantic AI, and LangGraph and LangChain are gone.

**Providers.** The registry's public API is unchanged: `generate`, `LLMRequest`/`LLMResponse`, `get_provider`, `list_providers`, `reload_providers`, presets, `llm_providers.json` and `LLM_FALLBACK_PROVIDER`. Underneath, each provider type now builds a Pydantic AI model:

| Type | Pydantic AI model |
|---|---|
| `openai` and the OpenAI-compatible presets | `OpenAIChatModel` |
| `ollama` | `OpenAIChatModel` on Ollama's OpenAI-compatible `/v1` API |
| `anthropic` | `AnthropicModel` (effort and the server-side refusal fallback kept) |
| `gemini` | `GoogleModel` |
| `mock` / `test` | `FunctionModel` (same deterministic text) |

- API keys still come only from `jarvis.kernel.secrets`.
- A plugin provider type that overrides only `generate()` still works, without native tools.

**Native tool calling.**
- When an agent has tools and its provider supports native tool calling, tools are sent as function definitions and come back as tool calls.
- Each call goes through the permission engine as before: ALLOW runs the tool and DENY reports the denial back to the model. REVIEW creates the same `ExecutionApprovalRequest` and pauses the execution (`WAITING_FOR_APPROVAL`) until a person decides.
- Malformed arguments are fed back as errors. `MAX_TOOL_ROUNDS` still bounds the loop.
- Other providers, and any provider with `options.native_tools = false`, keep using `TOOL: name({...})` lines. `MEMORY:` lines work in both modes.
- The `context_prepared` event records which mode ran (`tool_mode`).

**Fallback.** The agent tool loop calls `llm.chat()`, which runs on a Pydantic AI `FallbackModel` when `LLM_FALLBACK_PROVIDER` is set. The reason for any fallback is recorded in `llm_call_completed`. An unknown or misconfigured provider falls back the same way.

**Executor.** `SimpleAgentExecutor` is now a plain loop: call the model, run tools, feed results back. Its constructor, its methods and every execution event name are unchanged, so the facade needed no change.

**Dependencies:**
- Removed `langgraph`, `langchain-core` and `langchain-community`.
- Added `pydantic-ai-slim[openai,anthropic,google]` and `httpx2`. `httpx2` is the HTTP client the official `openai`, `anthropic` and `google-genai` SDKs and Pydantic AI now use; it was checked to come from PyPI as their shared dependency.
- The lockfile holds no `langchain*`, `langgraph` or `litellm` package.

**Behaviour changes to know about:**
- Ollama is reached through `<OLLAMA_BASE_URL>/v1`; the unused `model_options` option is gone.
- SDK retries stay off for OpenAI-compatible, Ollama and Gemini providers; the fallback provider handles failures. Anthropic keeps two. Set `options.max_retries` to change this.
- Agents with tools on a capable provider switch to native tool calling, and their prompt says so. Local models without tool support should set `"native_tools": false`, as the LM Studio example now does.
- After a tool approval the execution completes without calling the model again, as before.

**Tests:**
- The provider tests now check the requests on the wire through a mock transport.
- 13 new tests cover the native tool loop, deferred approval and approval, denial, bad arguments, round limits, `MEMORY:` lines with native tools, the directive path, the function definitions sent to OpenAI, and `FallbackModel` (an HTTP error and an unknown provider).
- After merging with steps 3 and 4, 258 tests pass; none needs the network.

Checked by hand on a scratch SQLite home:
- An agent on the mock provider with a tool runs in native mode and completes.
- An agent pointed at an unreachable Ollama falls back to mock, with the reason recorded.

## Step 5: surfaces become clients

Built as two parallel branches from step 4 (MCP; desktop and confirmations), merged one after the other.

### MCP
- **Official SDK:** the MCP server runs on the official MCP Python SDK (a low-level `Server` over stdio). The server name is still `jarvis-mcp-server`, and the 38 tools keep their names, descriptions and input schemas byte for byte. Claude Desktop's entry is unchanged (`jarvis.exe` with args `["mcp"]`, or the `mcp_server.py` shim).
- **Defined once:** each tool lives in `jarvis/mcp/tools.py` as one spec (name, description, schema, service call, result), so the tool list and the dispatch cannot drift. A test checks for 38 unique tools, each with a handler.
- **A thin client:** tools reach the engine only through `jarvis.client.JarvisClient`. The first call starts the service with `ensure_service()` if it isn't running (a cold start takes a few seconds), and a lost service is reconnected once. The MCP server no longer opens the database or spawns worker processes; background jobs run on the service's embedded worker (`worker_spawned` stays `false`).
- **New REST routes**, all through the facade, each with a client method:
  - `GET /api/v1/workers`
  - `GET /agents/{id}/active-version`
  - `GET /workflows/{id}/graph`
  - `GET /conversations`
  - `GET /memory/search`
  - `POST /memory/decay`
  - filters on executions (`status`, `type`, `limit`), jobs (`status`, `limit`) and audit (`agent_id`, `tool_name`)
  - `min_importance` on the memory context
- **Errors:** tool output is the same JSON text. Error results now set MCP's `isError`. Any 404 reads `Error: <detail>`, a validation error reads `Error executing tool '<name>': <message>`, and a 403 from the service reads "This approval can only be confirmed on the Jarvis desktop."
- **Tests:** tool tests run tool → client → REST → facade in-process against a temporary SQLite database (shared `service_client` fixture), with no network. Further tests cover the SDK server itself and every new route and client method. After merging with step 6, 265 tests pass.

### Desktop and confirmations

**The HUD is a client of the engine service.**
- `jarvis desktop` runs `ensure_service()` (starting `jarvis serve` in the background if needed), loads pending approvals and the 20 most recent jobs over REST, then follows `/api/v1/events` and republishes the typed events on the HUD's own bus. It reloads that state over REST on every reconnect, because a restarted service has no event history.
- Only engine events are accepted from the network: jobs, executions, approvals, notices, connectors, schedules and memory. The service can never send input to the HUD or approve anything.
- Every HTTP call runs off the GUI thread.
- A header chip shows the link state: DEMO, CONNECTING, ONLINE, RECONNECTING or OFFLINE. If the service can't start, the HUD stays up offline and keeps retrying.
- `--demo` and `--benchmark` keep the offline mock.
- Home shows a pending-approvals count and a "Review approvals" action. Jobs shows real engine jobs. Connectors reads "No connectors yet" until Phase 4. A new approval opens the HUD and shows a Notice.

**Tool effects.**
- Every tool declares an `effect`: `none`, `spend`, `message` or `irreversible`. Unknown labels count as irreversible.
- Tools whose effect is not `none` always need approval, even when an agent's policy allows them, and workflow tool nodes can't run them. This holds for native tool calls (step 6) and `TOOL:` lines alike, because both go through the permission engine.
- Their approvals are flagged `on_screen_only`, and `ApprovalRequested` carries the flag and a one-line summary of the arguments.
- Migration `0002` adds `tools.effect` and `execution_approval_requests.on_screen_only`. It skips columns that already exist, so databases adopted from the old `create_all` still upgrade.

**ConfirmToken.**
- The desktop and the service share a pairing key in the OS keyring (`DESKTOP_PAIRING_KEY`).
- When the confirmation sheet appears for an on-screen-only approval, the desktop proves the pairing (an HMAC of the approval id; the key never travels) and `POST /api/v1/approvals/{id}/confirm-token` mints a token. The token is single use, bound to that approval, valid for two minutes and kept in memory only.
- Approving needs the token in `X-Jarvis-Confirm`, checked in the facade. Without it the service refuses with 403, so REST and MCP clients, including an LLM driving MCP, can list and reject these approvals but never approve them. Rejecting needs no token.
- Generic approvals are unchanged.
- Limit: any process running as the same Windows user can read the keyring. The guarantee covers API callers, not malware on the machine.

**Confirmation sheet.**
- One pending approval at a time: the tool, a one-line summary of its arguments, an ON-SCREEN ONLY badge with a warning, and Reject and Approve buttons.
- Keys go through the same `InputEvent`s gestures and voice will use: Enter decides the focused button, the arrows and Tab switch buttons, and Esc closes the sheet without deciding. An APPROVALS chip in the header reopens it.
- On-screen-only approvals focus Reject by default, so a stray Enter can't approve a spend.
- A failed decision leaves the approval pending and says why in one line.
- Theme tokens only; no colour literals.

**Tests:**
- 18 new tests cover effects and the always-review rule, the ConfirmToken rules (403 without a token, forged pairing proofs, single use, wrong approval, expiry, rejecting without a token, generic approvals unchanged), the bridge with a fake client, the real QML sheet offscreen, and `--demo` and `--benchmark` staying offline.

**After merging all three parallel branches (steps 5a, 5b and 6):** 283 tests pass, and `jarvis desktop --benchmark 3` runs at about 123 fps.

## Where this leaves Jarvis

All six steps of `docs/ARCHITECTURE.md` are done:
- **One service:** `jarvis serve` is the engine, on localhost behind a token.
- **Clients:** the desktop HUD, Claude Desktop (MCP), REST and the CLI.
- **On-screen approvals:** anything that spends money, sends a message or cannot be undone can only be approved on the HUD's confirmation sheet.
- **Holodesk Phase 2 (gestures)** builds on this base, once the owner approves starting it.
