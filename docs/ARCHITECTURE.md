# Jarvis unified architecture

Proposed and **approved by the owner on 2026-12-19**. Progress is tracked under [Migration steps](#migration-steps).

## Summary

Jarvis today is two systems that happen to share a repo. The agent runtime (`app/`) has an LLM provider layer, jobs, a queue, a scheduler, workers, memory and human approval gates, but it has no live event stream, no authentication, and it assumes MySQL. The desktop assistant (`holodesk/`) has a typed event bus and a HUD, and its roadmap plans a second LLM layer (Phase 3), a second job engine (Phase 5), a second memory (Phase 7) and a second confirmation gate. Separately, the MCP server is 1,400 lines that call services directly instead of sharing a code path with the REST API.

The upgrade makes one product with one engine and several surfaces:

- **One engine service** (`jarvis serve`) owns the database, agents, workflows, LLM calls, tools and connectors, memory, approvals, jobs, workers and the scheduler.
- **Every surface is a client of it:** the Jarvis desktop HUD, the REST API, the MCP server for Claude Desktop and the CLI. They all go through one application facade and see the same live events.
- **One event vocabulary and bus** (today's Holodesk bus, promoted to the kernel) runs inside the service and is streamed to clients over a WebSocket. The HUD re-publishes those events locally, so a `JobUpdate` looks the same whether a keyboard demo or a real worker produced it.
- **Holodesk's roadmap shrinks.** Its LLM core, job engine, memory and confirmation gate become uses of the engine instead of rebuilds.

## Owner decisions (2026-12-19)

| Question | Decision |
|---|---|
| How surfaces share the engine | **One engine service.** The HUD, MCP server and REST clients connect to it; the HUD and the MCP server start it if it isn't running. Routines keep running when the HUD is closed. |
| LLM layer | **Pydantic AI underneath.** The provider registry, `llm_providers.json`, the `/llm/providers` API and fallback stay; the providers are implemented on Pydantic AI models, which brings native tool calling and validated structured output. This keeps the hard rule. |
| Default database | **SQLite by default, MySQL opt-in.** A zero-setup database file in the user's app-data folder; `DATABASE_URL` still selects MySQL for server deployments. Alembic migrations replace `create_all`. |
| Naming | **Jarvis** is the main name everywhere, the desktop app included: `jarvis desktop`, a window and HUD header titled JARVIS. **Holodesk** survives only as subtext, such as the HUD's subtitle. |
| Git baseline | **Committed first:** `01eb46c` (runtime gap fixes), `afb3826` (git_diff fix), `4f7bf9c` (Holodesk Phase 1 and the single codebase). |

## Target shape

```mermaid
flowchart LR
  subgraph Surfaces
    HUD["Jarvis desktop HUD<br/>jarvis desktop"]
    MCP["MCP server<br/>jarvis mcp"]
    CLI["CLI<br/>jarvis ..."]
    EXT["REST clients"]
  end
  subgraph Service["Engine service · jarvis serve"]
    API["REST v1 + WebSocket events<br/>localhost, token auth"]
    FAC["Jarvis facade<br/>commands · queries · subscriptions"]
    BUS(("event bus"))
    subgraph Engine
      AS["assistant<br/>intents, persona"]
      AG["agents and workflows"]
      LLM["LLM registry<br/>on Pydantic AI"]
      TL["tools and connectors<br/>manifests, host allow-list"]
      POL["policy<br/>permissions, approvals, ConfirmToken"]
      MEM["memory"]
      JOB["jobs, queue, scheduler, workers"]
    end
    DB[("SQLite by default<br/>MySQL opt-in")]
  end
  HUD -- "jarvis.client" --> API
  MCP -- "jarvis.client" --> API
  CLI -- "jarvis.client" --> API
  EXT --> API
  API --> FAC
  FAC --> Engine
  Engine --> DB
  Engine -- "domain events" --> BUS
  BUS -- "stream" --> API
```

Inputs stay on the desktop. Gesture, voice and keyboard turn into `InputEvent`s on the HUD's local bus, as they do now. Only intents, commands and approval decisions cross to the service, and only events come back.

### Package layout

One top-level package, `jarvis`, replaces `app/` and `holodesk/`:

```text
jarvis/
  cli.py              # the one `jarvis` command: serve, desktop, mcp, worker, db, secrets, admin
  kernel/             # shared foundations; no Qt, no domain logic
    config.py         #   one Settings: defaults < jarvis.toml < .env < environment; app-data paths
    secrets.py        #   OS keyring first, environment variable fallback (servers, CI)
    events.py         #   every event type: input, UI, domain (JobUpdate, ApprovalRequested, ...)
    bus.py            #   the async bus from Holodesk, plus thread-safe emit for the sync engine
    db.py             #   SQLAlchemy engine and sessions; SQLite (WAL) or MySQL
    net.py            #   HTTP client that refuses hosts outside a connector's manifest
  engine/             # today's app/runtime, app/services, app/models, app/schemas
    facade.py         #   Jarvis: the only entry point surfaces use
    models/  schemas/ #   ORM and DTOs, as today
    agents/  workflows/  llm/  tools/  memory/  jobs/  conversations/  projects/
    connectors/       #   connector protocol, manifests, registry (Holodesk Phase 4 lands here)
    policy/           #   permission engine, approvals, ConfirmToken, audit
    assistant/        #   utterance -> Intent -> action, persona (Holodesk Phase 3 lands here)
  service/            # the engine host
    app.py            #   FastAPI: REST v1, /events WebSocket, /health; starts workers and scheduler
    api/v1/           #   routers call the facade only
  client/             # typed Python client for the service (HTTP + WebSocket), auto-start helper
  mcp/                # MCP server for Claude Desktop; a thin client of the service
  desktop/            # today's holodesk/ package: ui/, input/, QML, shaders, themes
  config/persona/jarvis.toml
migrations/           # Alembic
tests/                # kernel/ engine/ service/ mcp/ desktop/ e2e/
```

**Where today's code goes:**

| Today | Becomes |
|---|---|
| `app/models`, `app/schemas`, `app/services`, `app/runtime` | `jarvis/engine/` grouped by capability (agents, workflows, jobs, ...) |
| `app/core/config.py`, `app/core/db.py` | `jarvis/kernel/config.py`, `jarvis/kernel/db.py` |
| `app/api/v1/`, `main.py` | `jarvis/service/`; `main.py` stays as a one-line shim for a while |
| `mcp_server.py` (1,400 lines) | `jarvis/mcp/` on the official MCP Python SDK; `mcp_server.py` stays as a shim so existing Claude Desktop configs keep working |
| `scripts/admin_cli.py`, `init_db.py`, `seed_demo.py` | `jarvis admin`, `jarvis db upgrade`, `jarvis db seed` |
| `holodesk/core/events.py`, `holodesk/core/bus.py` | `jarvis/kernel/events.py`, `jarvis/kernel/bus.py` |
| `holodesk/` (ui, input, config/themes) | `jarvis/desktop/` |
| `holodesk/input/mock_source.py` | kept for `jarvis desktop --demo`; real data comes from the service |

## How the pieces work together

### The facade

`jarvis.engine.facade.Jarvis` is the application's one API: submit a task, run or resume a workflow, decide an approval, list jobs, query memory, manage agents, schedules and settings, and subscribe to events. REST routers, the MCP server's tools and CLI commands become thin adapters over it. Today REST and MCP each build services and run executors in their own way.

The engine stays synchronous (SQLAlchemy sessions, worker threads); it works and is tested, and rewriting it as async buys nothing. The service runs facade calls in a thread pool, and the engine publishes events through the bus's thread-safe `emit`.

### Events

The kernel owns every event type. Holodesk's input and UI events stay as they are. The engine adds domain events: `ExecutionUpdated`, `ApprovalRequested`, `ApprovalResolved`, `JobUpdate`, `ScheduleFired`, `MemoryChanged`, `ConnectorStatus` and `Notice`.

- **In the service:** the engine publishes each event on the bus as well as writing today's `execution_events` and `audit_events` rows. The rows remain the durable audit trail; the bus is the live view.
- **To clients:** `/api/v1/events` streams events as JSON over a WebSocket, with a replay cursor so a reconnecting client catches up.
- **On the desktop:** `jarvis.client` turns the stream back into the same typed events on the HUD's local bus. The Jobs, Connectors and Home panels need no knowledge of the network.

### Approvals and the ConfirmToken

The permission engine's REVIEW decision becomes the single confirmation mechanism.

- **Generic tool reviews** (for example an agent that wants `git_diff` under a `requires_approval` policy) can be decided from the HUD, REST, MCP or CLI, as today.
- **On-screen-only actions:** anything a manifest marks as spending money, sending a message or irreversible can only be approved on the desktop. When the HUD shows the confirmation sheet, the service issues a single-use ConfirmToken bound to that approval and to the paired desktop. The decision is accepted only with that token, so REST and MCP clients cannot approve these actions. This is how the hard rule "a `ConfirmToken` only the UI confirmation sheet can mint" carries over to a client and service setup.

### Assistant, connectors, routines and memory

- **Assistant (Holodesk Phase 3):** a built-in Jarvis agent in the engine. It turns an utterance into a validated `Intent` with Pydantic AI structured output, using the persona from `config/persona/jarvis.toml` and memory, then acts through the same tools, policy and jobs as every other agent. The HUD streams the reply and speaks it.
- **Connectors (Phase 4):** engine tools with a manifest: tier, capabilities, auth kind, the only hosts they may reach (enforced by `kernel/net.py`), and the actions that need confirmation. Today's built-in file tools become the first connector, "workspace".
- **Routines and jobs (Phase 5):** "play my focus playlist at 9 every weekday" becomes an engine schedule plus a job. The engine already has jobs, a queue, retries, a scheduler and workers; what's left is retry jitter and wiring the Jobs panel to it.
- **Memory (Phase 7):** engine memory gains a `user` scope for preferences ("my usual ride"); embeddings via sqlite-vec come later.

### LLM layer on Pydantic AI

- **Unchanged outside the layer:** provider names, `llm_providers.json`, `LLM_PROVIDERS_JSON`, `GET /llm/providers` and `LLM_FALLBACK_PROVIDER` work as now.
- **Providers on Pydantic AI:** each provider type maps to a Pydantic AI model (Ollama, OpenAI-compatible, Anthropic, Gemini). Fallback uses `FallbackModel`; the mock provider uses Pydantic AI's test models.
- **Native tool calling:** the agent executor moves from text directives (`TOOL: name({...})`) to native tool calls. Every call still goes through the permission engine, and REVIEW pauses the execution using Pydantic AI's tool-approval (deferred tools) support. The directive protocol stays as a fallback for models without tool support.
- **Dependencies:** the agent loop then no longer needs LangGraph, so LangGraph, `langchain-core` and the unused `langchain-community` come out. That shrinks the Phase 6 installer.

### Storage, configuration and secrets

- **Database:** SQLite at `%LOCALAPPDATA%\Jarvis\jarvis.db` by default, with WAL, foreign keys and a busy timeout. Set `DATABASE_URL` for MySQL. Alembic owns the schema: the service upgrades on start, and existing MySQL databases are stamped at the baseline so no data moves.
- **App data:** `%LOCALAPPDATA%\Jarvis\` holds the database, `jarvis.toml`, the desktop settings and logs. The desktop settings already live there as `desktop.json`; the older `%LOCALAPPDATA%\Holodesk\settings.json` is copied over once.
- **Secrets:** API keys come from the OS keyring (`jarvis secrets set GEMINI_API_KEY`), with environment variables as the fallback for servers and CI. `.env` keeps non-secret settings only. If it still holds a `*_API_KEY`, Jarvis warns, and `jarvis secrets import` moves the key into the keyring. This brings the runtime under the hard rule "no secrets in plaintext files".

### The service process

- **Start:** `jarvis serve` runs in the foreground; `jarvis service start|stop|status` runs it in the background. The HUD and the MCP server check `/health` and start the service if needed. A lock file in app-data keeps one instance per user.
- **Workers and scheduler:** they run inside the service by default (`WORKER_CONCURRENCY` threads). `jarvis worker` still runs extra out-of-process workers for MySQL deployments.
- **Security:** the service binds to `127.0.0.1` (today's default is `0.0.0.0`), and every client presents a token generated on first run and kept in the keyring. The REST API has no authentication today.

## Migration steps

Each step keeps the app runnable, keeps or extends the tests, lands as its own commit, and changes no behaviour beyond what it lists.

1. ✅ **One package** (done 2026-12-19). Move `app/` and `holodesk/` into `jarvis/` (kernel, engine, service, mcp, desktop) and rewrite imports. Add the `jarvis` CLI (the `holodesk` command is retired in favour of `jarvis desktop`); keep `main.py` and `mcp_server.py` as shims; reorganise the tests by layer. No behaviour change.
2. ✅ **Kernel** (done 2026-12-19). One Settings with app-data paths; shared events and bus with thread-safe emit; SQLite default with WAL and an Alembic baseline (MySQL opt-in, existing databases stamped); keyring secrets with environment fallback and `jarvis secrets`.
3. ✅ **Facade and domain events** (done 2026-12-19). Add the `Jarvis` facade; REST routers and MCP tools call only the facade; the engine publishes domain events alongside today's event rows.
4. ✅ **Engine service** (done 2026-12-19). `jarvis serve` hosts the engine, workers and scheduler; REST, the `/events` WebSocket with replay, a localhost bind, token auth, a single-instance lock and auto-start. Add `jarvis.client`.
5. ✅ **Surfaces become clients** (done 2026-12-19). The MCP server moves to the official MCP SDK as a thin client, with its 38 tools generated from the facade. The HUD connects to the service: real jobs, connectors, notices and approvals (with the ConfirmToken sheet). `--demo` keeps the offline mock.
6. ✅ **LLM on Pydantic AI** (done 2026-12-19). Re-implement providers on Pydantic AI behind the unchanged registry; native tool calling with deferred approval through the permission engine; directive fallback; remove LangGraph and LangChain.

After step 6, Holodesk Phase 2 (gestures) continues on the new base.

**Revised Holodesk roadmap:**

| Phase | Effect of the upgrade |
|---|---|
| 2. Gestures | Unchanged: desktop input. |
| 3. Voice and LLM core | Voice is unchanged; the LLM core becomes the engine's assistant on the Pydantic AI layer from step 6. |
| 4. Connectors | Built as engine connectors, so agents, workflows, MCP and the HUD can all use them. |
| 5. Job engine | Mostly exists; remaining work is retry jitter, routines and the Jobs panel. |
| 6. Packaging | One installer: HUD plus service, SQLite, keyring first-run wizard, optional start at login. |
| 7. Extras | Memory builds on the engine's memory (user scope, sqlite-vec). |

## Behaviour changes to expect

- **The MCP server needs the engine service.** It starts the service automatically. Today it works straight against the database.
- **Claude Desktop config:** the recommended command becomes `.venv\Scripts\jarvis.exe` with args `["mcp"]`. Configs that point at `mcp_server.py` keep working through the shim.
- **Default database:** a fresh install uses SQLite. Existing MySQL users set `DATABASE_URL` as they do now.
- **Network and auth:** the API listens on localhost only and requires a token.
- **API keys move from `.env` to the keyring.**
- **Tool calls:** agents use native tool calls on models that support them; text directives remain for others.

## Risks

| Risk | Mitigation |
|---|---|
| A big move breaks imports or history | Step 1 is moves and import rewrites only, committed alone, so git records renames; the full suite runs before the commit. |
| Existing MySQL data and Alembic disagree | The baseline migration is generated from today's models and checked against a fresh `create_all`; existing databases are stamped, not migrated. |
| SQLite locking with several workers | WAL, a busy timeout and the existing guarded claim; MySQL remains for heavy use. |
| Provider behaviour changes under Pydantic AI | Contract tests per provider type on mocked HTTP (as today's provider tests do) before switching; fallback and mock paths tested. |
| Claude Desktop stops seeing Jarvis tools | `mcp_server.py` shim, auto-start, and an MCP end-to-end test against a real service with the mock LLM. |
| Scope creep | Six separate steps, each green and reviewable; Holodesk feature work waits until step 6 lands. |

## Assumptions

- **Reach:** the service is for this machine only. Reaching it from a phone or another PC would need TLS and pairing, and is not part of this plan.
- **Start at login:** decided in Phase 6 (packaging); until then the HUD or the MCP server starts the service on demand.
