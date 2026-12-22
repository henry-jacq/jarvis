# Jarvis

> **A Secure, Context-Aware Agent Runtime & Orchestration Platform**

Jarvis is a self-hosted agent control plane designed to run AI agents securely while keeping persistent state outside the agents themselves. It integrates natively with **Claude Desktop** via the Model Context Protocol (MCP), exposing the entire control plane as 40 callable tools.

The same codebase holds the **Jarvis desktop app** (`jarvis desktop`), a holographic HUD called Holodesk; see [Jarvis Desktop](#-jarvis-desktop-holodesk-hud). Everything is one Python package, `jarvis`, with one command:

```text
jarvis/
  kernel/    configuration, database, typed events and the event bus
  engine/    agents, workflows, LLM providers, tools, policy, memory, jobs, models and schemas
  service/   the engine service: REST API, event stream, worker, scheduler (jarvis serve)
  client/    typed Python client for the service, and ensure_service()
  mcp/       MCP server for Claude Desktop                                (jarvis mcp)
  desktop/   the desktop HUD                                              (jarvis desktop)
  cli/       the `jarvis` command
```

The target architecture, and the steps toward it, are in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Changelog

- **2026-12-22:** Added connectors for apps, files, music, calendar, email and hand-offs.

---

## ⚡ Core Architecture & Principles

- **Stateless Agents, Persistent State** — Memory, config, projects, conversations, workflows, executions, and jobs are stored centrally in one database (SQLite by default, MySQL opt-in). Agents only receive a bounded `ExecutionContext` per invocation.
- **No Direct DB Access** — Agents never receive credentials or raw SQL. All state retrieval is mediated by trusted services: *Context Builder*, *Memory Manager*, *Permission Engine*, *Queue Service*, *Workflow Service*.
- **Dynamic Workflows & Human-in-the-Loop (HITL)** — Multi-agent workflows with conditional edge routing (`condition_expression`, evaluated by a restricted expression interpreter — never Python `eval`), `human_approval` gates, and checkpointed resume pinned to the workflow version the run started on. Agent nodes run as child executions, so tool gates inside a workflow pause and resume it too.
- **Zero-Trust Permission Engine** — Tools are gated outside model reasoning: default-deny, with `allowed` (or `*`), `denied` and `requires_approval` lists (`ALLOW` / `DENY` / `REVIEW`). `REVIEW` pauses the execution until a human approves, then the tool runs. Built-in file tools are confined to `TOOL_WORKSPACE_ROOTS` plus the project's local repository.
- **Dynamic Worker Spawning** — Background workers are tracked in the DB (`worker_processes` table). When a background job is submitted and no healthy worker is detected, one is spawned automatically as a subprocess. Workers register on startup and emit a heartbeat every 10 seconds; stale heartbeats (>30s) mark a worker as `CRASHED` and trigger a fresh spawn.
- **Generic DB Queue & Async Workers** — Durable queue (`queue_messages`) stores generic work payloads with atomic claiming, backoff retries, and optional Redis dispatch (`REDIS_URL`).
- **Conversations & Long-Lived Project Workspaces** — Conversations can evolve into Projects containing objectives, tasks, documents, research, and execution history.
- **System App Settings & Workflow Limits** — Graphs are validated at publish time (`MAX_NODES`, unique keys, single entry node, one default edge per node, safe conditions). Runs are bounded by `MAX_WORKFLOW_STEPS` and agents by `MAX_TOOL_ROUNDS`. `MAX_WORKFLOW_DEPTH` and `MAX_PARALLEL_BRANCHES` are reserved for nested/parallel workflows (not yet implemented).

---

## 🏗 System Architecture

```text
Claude Desktop (MCP)          Client / REST API
        │                             │
        └──────────┬──────────────────┘
                   │
              FastAPI V1
                   │
   ┌───────────────┴───────────────────────────────┐
   │                                               │
   SimpleAgentExecutor / StaticWorkflowExecutor    JobManager / SchedulerService
   │                                               │
   Context Builder & Workflow Compiler        Generic DB Queue (queue_messages)
   │                                               │
   Memory / App Settings / Workflows          WorkerManager (auto-spawn)
   Project / Conversations / Checkpoints           │
   (SQLite/MySQL System of Record)            WorkerEngine subprocess
   │                                       ├─ DB heartbeat every 10s
   └───────────────┬───────────────────────┘
                   │
         Agent tool loop (native tool calls)
                   │
   LLM Providers on Pydantic AI (Ollama / OpenAI-compatible / Anthropic / Gemini)
                   │
       Execution Results, Checkpoints & HITL Approvals
```

---

## 🚀 Quickstart

### 1. Environment Setup
Needs [uv](https://docs.astral.sh/uv/); it installs Python 3.12 itself and creates `.venv` from the hashed lockfile (`uv.lock`).
```bash
uv sync
```
Prefix commands with `uv run` (as below), or activate `.venv` first (`.\.venv\Scripts\activate` on Windows, `source .venv/bin/activate` elsewhere).

### 2. Configure
Nothing is required. By default Jarvis keeps its data in one per-user folder, `%LOCALAPPDATA%\Jarvis` (set `JARVIS_HOME` to move it):

| File | What |
|---|---|
| `jarvis.db` | the SQLite database (WAL mode) |
| `jarvis.toml` | optional settings, e.g. `PORT = 8100` |
| `desktop.json` | desktop HUD settings |

Settings come from, highest first: environment variables, `.env` in the repo (development, see `.env.example`), `jarvis.toml`, built-in defaults. To use MySQL instead of SQLite, set `DATABASE_URL=mysql+pymysql://user:pass@localhost:3306/jarvis`.

**API keys live in the OS keyring** (Windows Credential Manager), never in plaintext files:
```bash
uv run jarvis secrets set GEMINI_API_KEY   # prompts for the value
uv run jarvis secrets list                 # where each key comes from (never the value)
uv run jarvis secrets import               # move keys out of .env into the keyring
```
Environment variables still work (servers, CI); keys found in `.env` work too, with a warning.

### 3. Initialize & Seed Database
The schema is managed by Alembic migrations (`jarvis/engine/migrations/`) and brought up to date automatically when the service starts. Databases created before migrations existed are adopted in place (stamped), never rebuilt. To do it by hand, or to load demo agents, workflows, schedules and project workspaces:
```bash
uv run jarvis db init      # creates the MySQL database if needed, then migrates
uv run jarvis db seed      # optional demo data
uv run jarvis db revision -m "add x"   # development: generate a migration after changing models
```

### 4. Run the API Server
```bash
uv run jarvis serve      # one instance per user; a second one refuses to start
uv run jarvis status     # is it running? agents, jobs, approvals, workers
```
API docs available at [http://localhost:8000/docs](http://localhost:8000/docs).

**Localhost and a token.** The service listens on `127.0.0.1` by default. Every API route, except `/`, `/health` and the docs, needs the service token, which is generated on first start and kept in the OS keyring (`JARVIS_SERVICE_TOKEN` overrides it for CI):
```bash
curl -H "Authorization: Bearer $(uv run jarvis token)" http://localhost:8000/api/v1/agents
```
The interactive docs page does not send the token yet, so try authenticated calls from curl or the Python client.

**Live events.** `ws://localhost:8000/api/v1/events` streams engine events (job updates, execution steps, approvals, schedules, memory changes) as `{"type": ..., "data": ...}` JSON. Pass `?after=<event id>` to replay what you missed; the token goes in the `Authorization` header or `?token=`.

**From Python:**
```python
from jarvis.client import JarvisClient, ensure_service

ensure_service()                      # starts `jarvis serve` in the background if needed
with JarvisClient() as jarvis:        # finds the address (service.json) and the token (keyring)
    print(jarvis.status())

async for event in JarvisClient().events():
    print(event)                      # typed events: JobUpdate, ExecutionUpdated, ApprovalRequested, ...
```

> **Note:** You no longer need to manually start a background worker. Workers are spawned automatically when a background job is submitted via MCP or the REST API. To start one manually anyway:
> ```bash
> uv run jarvis worker --worker-id my-worker
> ```

---

## 🧠 LLM Providers

Every agent version names a provider in `model_provider` and a model in `model_name`. Calls go through the provider registry in `jarvis/engine/llm/`, which runs every provider on [Pydantic AI](https://ai.pydantic.dev):

| Type | Protocol | Built-in instances |
|---|---|---|
| `ollama` | Ollama's OpenAI-compatible `/v1` API | `ollama` |
| `openai` | OpenAI Chat Completions (any compatible server) | `openai`, `groq`, `openrouter`, `deepseek`, `mistral`, `together`, `xai`, `lmstudio` |
| `anthropic` | Anthropic Messages API | `anthropic` |
| `gemini` | Google Gemini API | `gemini` |
| `mock` | Offline, deterministic | `mock`, `test` |

**Configure**: store keys in the OS keyring with `jarvis secrets set OPENAI_API_KEY` (also `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, …). To add endpoints or change defaults, copy `llm_providers.example.json` to `llm_providers.json`, or put the same JSON in `LLM_PROVIDERS_JSON`. Each entry takes `type`, `base_url`, `api_key_env`, `default_model`, `timeout`, `headers` and `options`. An entry that reuses a built-in name only overrides the fields it sets.

**Tools**: agents whose provider supports it use native tool calling; every call still goes through the permission engine, and REVIEW pauses the execution for approval. Providers without tool support (or with `"native_tools": false` in their options) use `TOOL: name({...})` lines instead.

**Fallback**: by default, a failed provider call fails the execution. Set `LLM_FALLBACK_PROVIDER=mock` (or another provider name) to retry on that provider instead (a Pydantic AI `FallbackModel`). The result then carries `fallback_reason`, which is also recorded in the `llm_call_completed` execution event.

**Inspect**: `GET /api/v1/llm/providers` lists configured providers (keys redacted). `POST /api/v1/llm/providers/reload` re-reads the config.

**Add a new protocol**:
```python
from jarvis.engine.llm import LLMProvider, LLMResponse, register_provider_type

@register_provider_type("my-api")
class MyProvider(LLMProvider):
    def generate(self, request):
        ...  # call your API using self.config.base_url / api_key / options
        return LLMResponse(text=..., provider=self.config.name, model=..., input_tokens=..., output_tokens=...)
```
Then reference it from `llm_providers.json` with `"type": "my-api"`. The module defining it must be imported at startup (for example, add it to `jarvis/engine/llm/providers/__init__.py`).

---

## 🔌 Claude Desktop Integration (MCP)

Jarvis includes a native **Model Context Protocol (MCP)** server (`jarvis mcp`, in `jarvis/mcp/`) that gives **Claude Desktop** full control of the entire Jarvis platform through 40 tools — no separate server process required.

### Setup

Add Jarvis to `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "jarvis": {
      "command": "D:\\Playground\\Jarvis\\.venv\\Scripts\\jarvis.exe",
      "args": ["mcp"]
    }
  }
}
```

Reload Claude Desktop — Jarvis tools appear automatically.

> Older configs that run `python.exe mcp_server.py` keep working: `mcp_server.py` is now a small shim for `jarvis mcp`. Point them at `.venv\Scripts\python.exe` (not the retired `venv\`) after running `uv sync`.

### MCP Tool Reference (40 tools)

| Group | Tools |
|---|---|
| 📊 **Platform Status** | `jarvis_get_system_status` — health, counts, queue depth, live worker PIDs |
| 🤖 **Agent Management** | `jarvis_list_agents`, `jarvis_get_agent`, `jarvis_create_agent`, `jarvis_publish_agent_version` |
| ⚡ **Task Execution** | `jarvis_submit_task` — synchronous single-agent execution |
| 🔍 **Execution Inspection** | `jarvis_get_execution`, `jarvis_list_executions`, `jarvis_get_execution_events` |
| 🔁 **Workflow Management** | `jarvis_list_workflows`, `jarvis_get_workflow`, `jarvis_create_workflow`, `jarvis_execute_workflow` |
| ✅ **HITL Approvals** | `jarvis_list_pending_approvals`, `jarvis_submit_approval_decision` |
| 📋 **Project Management** | `jarvis_list_projects`, `jarvis_create_project`, `jarvis_get_project`, `jarvis_add_project_task` |
| 💬 **Conversations** | `jarvis_list_conversations`, `jarvis_create_conversation`, `jarvis_get_conversation_messages` |
| ⏰ **Scheduler** | `jarvis_list_schedules`, `jarvis_create_schedule`, `jarvis_evaluate_schedules`, `jarvis_get_schedule` |
| 🧠 **Memory** | `jarvis_query_memory`, `jarvis_propose_memory`, `jarvis_get_full_memory`, `jarvis_apply_memory_decay` |
| 🔧 **Jobs & Queue** | `jarvis_submit_background_job`\*, `jarvis_list_jobs`, `jarvis_get_job`, `jarvis_cancel_job` |
| 🖥 **Workers** | `jarvis_list_workers` — PIDs, heartbeat age, uptime, CRASHED detection |
| ⚙️ **Settings** | `jarvis_list_settings`, `jarvis_set_setting` |
| 🛡️ **Security & Audit** | `jarvis_query_audit_logs` |
| 🔌 **Connectors** | `jarvis_list_connectors`, `jarvis_run_connector_action` — private actions are refused, and anything with an effect waits for the desktop |

> \* `jarvis_submit_background_job` auto-spawns a worker subprocess if none are alive, then returns `worker_spawned: true` and the new PID.

### What Runs Without a Separate Process

| Feature | Needs standalone service? |
|---|---|
| All CRUD (agents, projects, memory, workflows, settings…) | ❌ No — direct DB via MCP subprocess |
| Synchronous task & workflow execution | ❌ No — runs in-process |
| HITL approval / resume | ❌ No — runs in-process |
| Background jobs (submit) | ❌ No — auto-spawns worker |
| Background jobs (execution) | ✅ Worker subprocess (auto-managed) |
| Auto schedule firing | ✅ Worker subprocess (auto-managed) |

---

## 🛠 Agent Tool & Memory Protocol

Agents call tools and propose memories with text directives. The context builder lists the agent's tools and this syntax in every prompt:

```text
TOOL: read_project_file({"file_path": "src/app.py", "max_lines": 200})
TOOL: git_diff()
MEMORY: {"scope": "project", "key": "db_engine", "content": "Uses MySQL 8", "importance": 0.8}
```

- Arguments are parsed as real JSON and checked against the tool's schema. Malformed calls are reported back to the model instead of running with empty arguments.
- Tool results go back to the model for another turn, up to `MAX_TOOL_ROUNDS` turns (default 3).
- Memory writes follow the agent's `memory_policy`: `write: false` blocks them, and `write_scopes` defaults to `["agent", "project"]`, so agents cannot write global memory unless you allow it.
- Memory in the prompt is limited to items at or above `MEMORY_MIN_IMPORTANCE`, ranked by importance, and trimmed to fit about 40% of the token budget. Decay deletes items below `MEMORY_EVICTION_THRESHOLD`.

**Edge conditions** can use `results["node_key"]`, `last` (the previous node's output), `task`, comparisons, `and`/`or`/`not`, `in`, `len()`, and `.lower()`/`.get()`-style methods. For example: `"'approved' in last.lower()"`. Conditional edges are checked in order; a node's single unconditional edge is the default; if nothing matches, the run ends.

**Tool nodes** in workflows run a fixed tool chosen by the workflow author: `config_override = {"tool": "git_diff", "args": {}}`.

---

## 🖥 Jarvis Desktop (Holodesk HUD)

The Jarvis desktop app is the assistant you see and talk to: a holographic HUD (Holodesk) with hand-gesture and offline voice control, a provider-agnostic LLM core and connectors for everyday apps. Windows 11 first. The brief, owner decisions and phased plan are in [`docs/holodesk/`](docs/holodesk/).

**Status:** the HUD, assistant, voice, hand gestures and connectors are built. Gestures, voice and the connectors still need their first run with a real webcam, microphone and accounts. The camera and microphone stay off until you turn them on.

The HUD is a client of the engine service and starts `jarvis serve` if needed. It shows real jobs, notices and pending approvals, and opens a confirmation sheet for each approval. Approvals for actions that spend money, send a message or can't be undone are marked ON-SCREEN ONLY and can only be approved here, with a single-use ConfirmToken.

```bash
uv run jarvis desktop            # the orb appears bottom-right; click it or press Space
uv run jarvis desktop --demo     # offline mock data, no service needed
uv run jarvis desktop --help     # --theme, --on-top, --opaque, --mic, --expanded, --demo, --benchmark
```

### Connectors

| Connector | What you can ask for | Needs |
|---|---|---|
| System | Volume, open an app, find or open a file | Nothing |
| Media | Play, pause, skip, what's playing, open a saved playlist | A music player |
| Calendar | What's on, free time, add an event | Google sign-in |
| Email | List, search and show mail, send, reply | Google sign-in |
| redBus, Zepto, Rapido | Open the site, or a QR code for your phone | Nothing: you book and pay there |

Adding an event and sending mail always wait for the confirmation sheet. Mail, calendar and file results stay on your PC and never go to a cloud model.

```bash
uv run jarvis connectors list                      # every connector and its actions
uv run jarvis connectors run system_volume level=40
```

To set up Google, follow [Setting up Google](docs/holodesk/PHASE4.md#setting-up-google-once-about-ten-minutes).

### Using the HUD

The orb is the collapsed HUD. Click it (or press Space) to open the panel; drag the orb or the panel header to move it. Every action below is also an input event, so gestures and voice will drive the same things in later phases.

| Keys | Action |
|---|---|
| Space | Wake / listen (opens the panel) |
| Esc | Stop listening, then collapse to the orb |
| ← →, Tab | Switch panel (Home, Jobs, Connectors, Settings) |
| 1 – 4 | Jump to a panel |
| ↑ ↓ | Move the highlight inside a panel |
| Enter | Select the highlighted item |
| Ctrl + arrows | Move the window |
| + / − | Zoom |
| P | Pin on top |
| T | Next theme |
| M | Waveform from the microphone (level only, red ring and "MIC LIVE" while on) |
| O | Opaque panel (fallback when transparency is unavailable) |
| F3 | Frame-rate meter |
| J, N, C | Mock job, mock notice, cycle the mock connector |
| Ctrl + Q | Quit |

Settings (theme, pin, fps meter, waveform source, panel style, orb position) are saved to `%LOCALAPPDATA%\Jarvis\desktop.json` (settings from the older `%LOCALAPPDATA%\Holodesk\settings.json` are copied over once).

### Themes

Every colour, radius, glow, timing and size comes from `jarvis/desktop/config/themes/<id>.toml`. Two ship: `jarvis-blue` (default) and `jarvis-ember`. Edit the active file while the app runs and the HUD restyles within a moment; a broken edit keeps the last good theme and says why in a toast and on the Settings panel. QML contains no colour literals (a test enforces it).

### Layout

```text
jarvis/kernel/events.py   typed events: InputEvent, CommandEvent, Notice, JobUpdate, ConnectorStatus, AudioLevel
jarvis/kernel/bus.py      async pub/sub with a replay log
jarvis/desktop/
  app.py                  composition root: builds the bus, wires layers, runs Qt + asyncio (qasync)
  config/                 theme tokens (pydantic-validated TOML) and user settings
  input/keyboard.py       keys -> the same InputEvents gestures and voice will emit
  input/audio.py          waveform level: synthetic by default, microphone opt-in
  input/mock_source.py    demo connectors, jobs and notices
  ui/state.py             pure reducer: input event -> HUD state + effects
  ui/bridge.py            QML facade: bus in, Qt properties and signals out
  ui/window.py            window geometry: the orb stays put while the panel opens around it
  ui/theme.py             theme singleton for QML, with hot reload
  ui/qml/                 Main, Orb, GlassPanel, Header, panels/, Waveform, HudParticles, Toast
  ui/shaders/             glass.frag (fill, scan lines, border, glow) and orb.frag, compiled to .qsb
```

After editing a shader, run `uv run python scripts/build_shaders.py`; a test fails if a `.qsb` is stale.

### Phase 1 exit criteria

- **60 fps on integrated graphics:** `uv run jarvis desktop --benchmark 20` tours every transition and prints frame timing. On the dev laptop (Intel UHD, picked by Qt over the RTX 3050; 144 Hz panel; Direct3D 11) it holds about 143 fps with a p95 frame time near 10 ms.
- **Swapping the theme file restyles everything:** press T, or edit the TOML while running.
- **All panel transitions work from the keyboard:** see the table above; covered by tests that drive the real QML.

---

## 🧪 Running Tests

```bash
uv run pytest
```

Tests mirror the package: `tests/kernel/`, `tests/engine/`, `tests/service/`, `tests/client/`, `tests/mcp/`, `tests/desktop/`, plus `tests/test_cli.py`.

**Engine (`tests/engine/`, 79 tests):** LLM providers on Pydantic AI, native tool calling with deferred approval, fallback, background workflow job execution, memory decay/eviction, vector retrieval stubs, dynamic workflows, HITL pause/resume, `REVIEW` tool policy gating, graph validation, multi-agent execution, checkpointing, generic queue operations, background job retries, cron scheduling, context building, memory management, conversations, built-in tools, domain events, and migrations that match the models exactly and adopt pre-migration databases.

**Desktop and kernel (`tests/desktop/`, `tests/kernel/`, 152 tests):** the service bridge and confirmation sheet, event bus (including publishing from worker threads), configuration sources and the app-data folder, SQLite pragmas, keyring secrets, input mapping, HUD state reducer, theme validation and hot reload, settings, window geometry, shader freshness, no colour literals in QML, and the real QML driven offscreen through every panel. No camera, microphone, network or MySQL needed.

**Service, client, MCP and CLI (37 tests):** the REST endpoints end to end, token auth, the event stream (replay and live domain events), the single-instance lock, the Python client against a real service on a loopback port, the MCP tools against a temporary database, command dispatch, and the `db`, `secrets`, `serve`, `status` and `token` commands.

**283 tests, ~40s.**

---

## 📌 REST API Overview

| Endpoint | Method | Description |
|:---|:---|:---|
| `/api/v1/settings` | `POST / GET` | System app settings |
| `/api/v1/conversations` | `POST / GET` | Conversations, messages, project suggestions |
| `/api/v1/projects` | `POST / GET` | Projects, objectives, tasks, documents |
| `/api/v1/agents` | `POST / GET` | Agents and version snapshots |
| `/api/v1/workflows` | `POST / GET` | Workflows, versions, multi-agent execution, checkpoints |
| `/api/v1/executions/approvals/pending` | `GET` | Pending HITL approval requests |
| `/api/v1/executions/{id}/approvals/{aid}/decision` | `POST` | Submit approval/rejection & resume |
| `/api/v1/queue` | `POST / GET` | Enqueue payloads, inspect queue status |
| `/api/v1/jobs` | `POST / GET` | Submit, cancel, and inspect background jobs |
| `/api/v1/schedules` | `POST / GET` | Recurring schedules (`cron` / `interval`) |
| `/api/v1/memory/candidate` | `POST` | Propose memory candidates (global / agent / project) |
| `/api/v1/tools` | `GET` | List registered tools and risk levels |
| `/api/v1/executions/submit` | `POST` | Synchronous single-agent execution |
