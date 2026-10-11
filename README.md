# Jarvis

> **A Secure, Context-Aware Agent Runtime & Orchestration Platform**

Jarvis is a self-hosted agent control plane designed to run AI agents securely while keeping persistent state outside the agents themselves. It integrates natively with **Claude Desktop** via the Model Context Protocol (MCP), exposing the entire control plane as 38 callable tools.

---

## ⚡ Core Architecture & Principles

- **Stateless Agents, Persistent State** — Memory, config, projects, conversations, workflows, executions, and jobs are stored centrally in MySQL. Agents only receive a bounded `ExecutionContext` per invocation.
- **No Direct DB Access** — Agents never receive credentials or raw SQL. All state retrieval is mediated by trusted services: *Context Builder*, *Memory Manager*, *Permission Engine*, *Queue Service*, *Workflow Service*.
- **Dynamic Workflows & Human-in-the-Loop (HITL)** — Multi-agent static & dynamic workflows with conditional edge routing (`condition_expression`), `human_approval` pause interrupts (`WAITING_FOR_APPROVAL`), and checkpoint resume handlers.
- **Zero-Trust Permission Engine** — Tools are gated outside model reasoning using runtime permission policies (`ALLOW`, `DENY`, `REVIEW`), creating interactive approval requests on `REVIEW` hits.
- **Dynamic Worker Spawning** — Background workers are tracked in the DB (`worker_processes` table). When a background job is submitted and no healthy worker is detected, one is spawned automatically as a subprocess. Workers register on startup and emit a heartbeat every 10 seconds; stale heartbeats (>30s) mark a worker as `CRASHED` and trigger a fresh spawn.
- **Generic DB Queue & Async Workers** — Durable queue (`queue_messages`) stores generic work payloads with atomic claiming, backoff retries, and optional Redis dispatch (`REDIS_URL`).
- **Conversations & Long-Lived Project Workspaces** — Conversations can evolve into Projects containing objectives, tasks, documents, research, and execution history.
- **System App Settings & Workflow Limits** — Centralized settings enforce `MAX_WORKFLOW_DEPTH` (3), `MAX_NODES` (20), `MAX_PARALLEL_BRANCHES` (5).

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
   (MySQL System of Record)               WorkerEngine subprocess
   │                                       ├─ DB heartbeat every 10s
   └───────────────┬───────────────────────┘
                   │
            LangGraph Harness
                   │
       Unified LLM Provider (Ollama / Cloud)
                   │
       Execution Results, Checkpoints & HITL Approvals
```

---

## 🚀 Quickstart

### 1. Environment Setup
```bash
python -m venv venv
.\venv\Scripts\activate        # Windows
# source venv/bin/activate     # Linux / macOS
pip install -r requirements.txt
```

### 2. Configure Environment
```bash
cp .env.example .env
```
Edit `.env` — key defaults:
```
DATABASE_URL=mysql+pymysql://root:root@localhost:3306/jarvis
HOST=0.0.0.0
PORT=8000
```

### 3. Initialize & Seed Database
Creates all tables (including `worker_processes`) and seeds demo agents, workflows, schedules, and project workspaces:
```bash
python scripts/init_db.py
python scripts/seed_demo.py   # optional demo data
```

### 4. Run the API Server
```bash
python main.py
```
API docs available at [http://localhost:8000/docs](http://localhost:8000/docs).

> **Note:** You no longer need to manually start a background worker. Workers are spawned automatically when a background job is submitted via MCP or the REST API. To start one manually anyway:
> ```bash
> python -m app.runtime.worker --worker-id my-worker
> ```

---

## 🔌 Claude Desktop Integration (MCP)

Jarvis includes a native **Model Context Protocol (MCP)** server (`mcp_server.py`) that gives **Claude Desktop** full control of the entire Jarvis platform through 38 tools — no separate server process required.

### Setup

Add Jarvis to `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "jarvis": {
      "command": "D:\\Playground\\Jarvis\\venv\\Scripts\\python.exe",
      "args": ["D:\\Playground\\Jarvis\\mcp_server.py"],
      "env": {
        "DATABASE_URL": "mysql+pymysql://root:root@localhost:3306/jarvis"
      }
    }
  }
}
```

Reload Claude Desktop — Jarvis tools appear automatically.

### MCP Tool Reference (38 tools)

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

## 🧪 Running Tests

```bash
pytest -v
```

Covers: background workflow job execution, memory decay/eviction, vector retrieval stubs, dynamic workflows, HITL pause/resume, `REVIEW` tool policy gating, graph validation, multi-agent execution, checkpointing, generic queue operations, background job retries, cron scheduling, context building, memory management, conversations.

**22 tests, ~1.5s.**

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
