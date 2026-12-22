"""The MCP tools: each defined once, with its schema, its service call and its result.

Every tool is a `ToolSpec`: name, description and input schema (what Claude Desktop sees)
plus a handler that calls the Jarvis service through `jarvis.client.JarvisClient` and
returns a JSON-able result. The tool list and the dispatch both come from `TOOLS`, so
they cannot drift apart. The service is the only thing the tools talk to.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from jarvis.client import ApiError, JarvisClient, ServiceUnavailable
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.schemas.conversation import ConversationCreate, MessageCreate
from jarvis.engine.schemas.job import JobCreate
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.schemas.project import ProjectCreate
from jarvis.engine.schemas.schedule import ScheduleCreate
from jarvis.engine.schemas.setting import AppSettingCreate
from jarvis.engine.schemas.workflow import (
    WorkflowAgentBindingCreate,
    WorkflowCreate,
    WorkflowEdgeCreate,
    WorkflowNodeCreate,
    WorkflowVersionCreate,
)

Handler = Callable[[JarvisClient, dict[str, Any]], Any]

MEMORY_SCOPES = ("global", "agent", "project")
DESKTOP_ONLY = "Error: This approval can only be confirmed on the Jarvis desktop."


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: Handler = field(repr=False)

    def definition(self) -> dict[str, Any]:
        """The tool as MCP lists it."""
        return {"name": self.name, "description": self.description, "inputSchema": self.input_schema}


#: Every tool, in the order Claude Desktop lists them.
TOOLS: dict[str, ToolSpec] = {}


def tool(name: str, description: str, input_schema: dict[str, Any]) -> Callable[[Handler], Handler]:
    def register(handler: Handler) -> Handler:
        if name in TOOLS:
            raise ValueError(f"MCP tool {name!r} is defined twice")
        TOOLS[name] = ToolSpec(name, description, input_schema, handler)
        return handler

    return register


def _detail(detail: Any) -> str:
    if isinstance(detail, list):  # FastAPI validation errors
        return "; ".join(str(item.get("msg", item)) if isinstance(item, dict) else str(item) for item in detail)
    return str(detail)


def run_tool(name: str, arguments: dict[str, Any], client: JarvisClient) -> str:
    """Run one tool and return its text result. `ServiceUnavailable` propagates so the caller can reconnect."""
    spec = TOOLS.get(name)
    if spec is None:
        return f"Error: Unknown tool '{name}'."
    try:
        result = spec.handler(client, arguments or {})
    except ServiceUnavailable:
        raise
    except ApiError as exc:
        if exc.status_code == 403:
            return DESKTOP_ONLY
        if exc.status_code == 404:
            return f"Error: {_detail(exc.detail)}"
        return f"Error executing tool '{name}': {_detail(exc.detail)}"
    except Exception as exc:  # noqa: BLE001  (reported to the caller as text)
        return f"Error executing tool '{name}': {exc}"
    return result if isinstance(result, str) else json.dumps(result, indent=2, default=str)


def _age(now: datetime, moment: datetime | None) -> float | None:
    if moment is None:
        return None
    if moment.tzinfo is None:  # SQLite returns naive UTC timestamps
        moment = moment.replace(tzinfo=timezone.utc)
    return round((now - moment).total_seconds(), 1)


def _iso(value: Any) -> str:
    """Format a timestamp the way str(datetime) does, whether it arrived as text or not."""
    if isinstance(value, str):
        try:
            return str(datetime.fromisoformat(value))
        except ValueError:
            return value
    return str(value)


# ── the tools ─────────────────────────────────────────────────────────────────


@tool(
    "jarvis_get_system_status",
    (
        "Get a full Jarvis platform health snapshot: online status, agent/workflow/project/schedule/job "
        "counts, pending HITL approvals, queue depth, and live worker process health (PIDs, heartbeat "
        "status)."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def get_system_status(client: JarvisClient, args: dict[str, Any]) -> Any:
    status = client.status()
    workers = status["workers"]
    return {
        "status":               "ONLINE",
        "agents":               status["agents"],
        "workflows":            status["workflows"],
        "projects":             status["projects"],
        "active_schedules":     status["active_schedules"],
        "total_jobs":           status["total_jobs"],
        "pending_jobs":         status["pending_jobs"],
        "pending_hitl_approvals": status["pending_approvals"],
        "queue_status":         status["queue"],
        "workers": {
            "active":         workers["active_count"],
            "pids":           workers["pids"],
            "worker_ids":     workers["worker_ids"],
            "crashed":        workers["crashed_count"],
        },
    }


@tool(
    "jarvis_list_workers",
    (
        "List all tracked background worker processes — PID, status (STARTING/RUNNING/STOPPED/CRASHED), "
        "last heartbeat age, and uptime. Use this to verify workers are alive or diagnose stale/crashed "
        "ones."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_workers(client: JarvisClient, args: dict[str, Any]) -> Any:
    now = datetime.now(timezone.utc)
    return [
        {
            "id":              w.id,
            "worker_id":       w.worker_id,
            "pid":             w.pid,
            "hostname":        w.hostname,
            "status":          w.status,
            "heartbeat_age_s": _age(now, w.last_heartbeat),
            "uptime_s":        _age(now, w.started_at),
            "started_at":      str(w.started_at),
            "stopped_at":      str(w.stopped_at) if w.stopped_at else None,
        }
        for w in client.list_workers()
    ]


@tool(
    "jarvis_list_agents",
    (
        "List all registered agents with id, name, role, status, and active_version_id."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_agents(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "id":                a.id,
            "name":              a.name,
            "role":              a.role,
            "purpose":           a.purpose,
            "status":            a.status,
            "active_version_id": a.active_version_id,
            "created_at":        str(a.created_at),
        }
        for a in client.list_agents()
    ]


@tool(
    "jarvis_get_agent",
    (
        "Get full details for a single agent including its active version config (system prompt, model, "
        "temperature, policies)."
    ),
    {'type': 'object',
     'properties': {'agent_id': {'type': 'string', 'description': 'Agent ID'}},
     'required': ['agent_id']},
)
def get_agent(client: JarvisClient, args: dict[str, Any]) -> Any:
    agent = client.get_agent(args["agent_id"])
    ver = client.active_agent_version(agent.id)
    return {
        "id":      agent.id,
        "name":    agent.name,
        "role":    agent.role,
        "purpose": agent.purpose,
        "status":  agent.status,
        "active_version": {
            "id":             ver.id,
            "version":        ver.version,
            "model_provider": ver.model_provider,
            "model_name":     ver.model_name,
            "temperature":    ver.temperature,
            "system_prompt":  ver.system_prompt,
            "tool_policy":    ver.tool_policy,
            "memory_policy":  ver.memory_policy,
            "context_policy": ver.context_policy,
        } if ver else None,
    }


@tool(
    "jarvis_create_agent",
    (
        "Create a new agent with an initial version. Specify name, role, system_prompt, model_provider, "
        "model_name and optional policies."
    ),
    {'type': 'object',
     'properties': {'name': {'type': 'string', 'description': 'Unique agent name'},
                    'role': {'type': 'string', 'description': "Agent role label (e.g. 'Planner', 'Coder')"},
                    'purpose': {'type': 'string',
                                'description': "Short description of the agent's purpose"},
                    'system_prompt': {'type': 'string',
                                      'description': 'System-level instruction for the agent'},
                    'model_provider': {'type': 'string',
                                       'description': "Configured LLM provider name: 'ollama', 'openai', "
                                                      "'anthropic', 'gemini', 'groq', 'openrouter', "
                                                      "'mock', or any custom name from llm_providers.json",
                                       'default': 'ollama'},
                    'model_name': {'type': 'string',
                                   'description': "Model name for the provider, e.g. 'llama3.2', "
                                                  "'claude-opus-5-5'",
                                   'default': 'llama3.2'},
                    'temperature': {'type': 'number',
                                    'description': 'Sampling temperature (0.0–1.0)',
                                    'default': 0.7},
                    'tool_policy': {'type': 'object',
                                    'description': 'Tool permission policy {allowed:[], denied:[], '
                                                   'requires_approval:[]}. Default-deny: only tools in '
                                                   "allowed (or '*') run; requires_approval tools pause "
                                                   'for a human.'},
                    'memory_policy': {'type': 'object',
                                      'description': 'Memory scope policy '
                                                     '{read_scopes:[global,agent,project], write:true, '
                                                     'write_scopes:[agent,project]}'},
                    'context_policy': {'type': 'object',
                                       'description': 'Context budget policy {max_tokens:4096}'}},
     'required': ['name', 'role', 'system_prompt']},
)
def create_agent(client: JarvisClient, args: dict[str, Any]) -> Any:
    version = AgentVersionCreate(
        system_prompt  = args["system_prompt"],
        model_provider = args.get("model_provider", "ollama"),
        model_name     = args.get("model_name", "llama3.2"),
        temperature    = args.get("temperature", 0.7),
        tool_policy    = args.get("tool_policy", {"allowed": [], "denied": []}),
        memory_policy  = args.get("memory_policy", {"read_scopes": ["global", "agent", "project"], "write": True}),
        context_policy = args.get("context_policy", {"max_tokens": 4096}),
    )
    agent = client.create_agent(AgentCreate(
        name            = args["name"],
        role            = args["role"],
        purpose         = args.get("purpose"),
        initial_version = version,
    ))
    return {
        "id":                agent.id,
        "name":              agent.name,
        "role":              agent.role,
        "active_version_id": agent.active_version_id,
        "status":            agent.status,
    }


@tool(
    "jarvis_publish_agent_version",
    (
        "Publish a new version of an existing agent (update prompt, model, temperature, or policies). The"
        " new version becomes the active one immediately."
    ),
    {'type': 'object',
     'properties': {'agent_id': {'type': 'string', 'description': 'Target agent ID'},
                    'system_prompt': {'type': 'string', 'description': 'New system prompt'},
                    'model_provider': {'type': 'string', 'description': 'LLM provider'},
                    'model_name': {'type': 'string', 'description': 'Model name'},
                    'temperature': {'type': 'number', 'description': 'Temperature'},
                    'tool_policy': {'type': 'object', 'description': 'Tool policy override'},
                    'memory_policy': {'type': 'object', 'description': 'Memory policy override'},
                    'context_policy': {'type': 'object', 'description': 'Context policy override'}},
     'required': ['agent_id', 'system_prompt']},
)
def publish_agent_version(client: JarvisClient, args: dict[str, Any]) -> Any:
    agent = client.get_agent(args["agent_id"])
    current = client.active_agent_version(agent.id)  # its values are the defaults
    ver = client.publish_agent_version(agent.id, AgentVersionCreate(
        system_prompt  = args["system_prompt"],
        model_provider = args.get("model_provider", current.model_provider if current else "ollama"),
        model_name     = args.get("model_name",     current.model_name     if current else "llama3.2"),
        temperature    = args.get("temperature",    current.temperature    if current else 0.7),
        tool_policy    = args.get("tool_policy",    current.tool_policy    if current else {}),
        memory_policy  = args.get("memory_policy",  current.memory_policy  if current else {}),
        context_policy = args.get("context_policy", current.context_policy if current else {}),
    ))
    return {
        "agent_id":   args["agent_id"],
        "version_id": ver.id,
        "version":    ver.version,
        "model":      f"{ver.model_provider}/{ver.model_name}",
    }


@tool(
    "jarvis_submit_task",
    (
        "Execute a single-agent task synchronously on the Jarvis control plane. Returns the full "
        "execution output."
    ),
    {'type': 'object',
     'properties': {'task': {'type': 'string', 'description': 'The task description for the agent'},
                    'agent_id': {'type': 'string',
                                 'description': 'Optional specific agent ID (uses first agent if omitted)'},
                    'project_id': {'type': 'string',
                                   'description': 'Optional project ID for context injection'}},
     'required': ['task']},
)
def submit_task(client: JarvisClient, args: dict[str, Any]) -> Any:
    agent_id = args.get("agent_id")
    if not agent_id:
        agents = client.list_agents()
        if not agents:
            return "Error: No agent found in system. Create one with jarvis_create_agent first."
        agent_id = agents[0].id
    run = client.run_task(task=args["task"], agent_id=agent_id, project_id=args.get("project_id"))
    return {
        "execution_id":  run.id,
        "status":        run.status,
        "output_data":   run.output_data,
        "total_tokens":  run.total_tokens,
        "execution_ms":  run.execution_time_ms,
        "error_message": run.error_message,
    }


@tool(
    "jarvis_get_execution",
    (
        "Inspect any execution record by ID — status, output, token usage, timing, and error message."
    ),
    {'type': 'object',
     'properties': {'execution_id': {'type': 'string', 'description': 'Execution ID to look up'}},
     'required': ['execution_id']},
)
def get_execution(client: JarvisClient, args: dict[str, Any]) -> Any:
    run = client.get_execution(args["execution_id"])
    return {
        "id":            run.id,
        "type":          run.type,
        "status":        run.status,
        "agent_id":      run.agent_id,
        "project_id":    run.project_id,
        "input_data":    run.input_data,
        "output_data":   run.output_data,
        "error_message": run.error_message,
        "input_tokens":  run.input_tokens,
        "output_tokens": run.output_tokens,
        "total_tokens":  run.total_tokens,
        "execution_ms":  run.execution_time_ms,
        "started_at":    str(run.started_at),
        "completed_at":  str(run.completed_at),
    }


@tool(
    "jarvis_list_executions",
    (
        "List recent executions. Filter by status (RUNNING, COMPLETED, FAILED, WAITING_FOR_APPROVAL) "
        "and/or type (SIMPLE, STATIC_WORKFLOW)."
    ),
    {'type': 'object',
     'properties': {'status': {'type': 'string',
                               'description': 'Filter by status e.g. COMPLETED, FAILED, RUNNING'},
                    'type': {'type': 'string', 'description': 'Filter by type: SIMPLE or STATIC_WORKFLOW'},
                    'limit': {'type': 'integer', 'description': 'Max records to return (default 20)'}},
     'required': []},
)
def list_executions(client: JarvisClient, args: dict[str, Any]) -> Any:
    runs = client.list_executions(status=args.get("status"), type=args.get("type"), limit=args.get("limit", 20))
    return [
        {
            "id":           e.id,
            "type":         e.type,
            "status":       e.status,
            "agent_id":     e.agent_id,
            "project_id":   e.project_id,
            "total_tokens": e.total_tokens,
            "execution_ms": e.execution_time_ms,
            "created_at":   str(e.created_at),
        }
        for e in runs
    ]


@tool(
    "jarvis_get_execution_events",
    (
        "Get the full ordered event trace for an execution — agent_start, llm_call, tool_request, "
        "memory_persisted, workflow_node_completed, etc. Great for debugging."
    ),
    {'type': 'object',
     'properties': {'execution_id': {'type': 'string', 'description': 'Execution ID'}},
     'required': ['execution_id']},
)
def get_execution_events(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {"event_type": e.event_type, "payload": e.payload, "timestamp": str(e.timestamp)}
        for e in client.execution_events(args["execution_id"])
    ]


@tool(
    "jarvis_list_workflows",
    (
        "List all multi-agent pipelines and Human-in-the-Loop workflows registered in Jarvis."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_workflows(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "id":                w.id,
            "name":              w.name,
            "description":       w.description,
            "status":            w.status,
            "active_version_id": w.active_version_id,
        }
        for w in client.list_workflows()
    ]


@tool(
    "jarvis_get_workflow",
    (
        "Get full workflow details including nodes, edges, agent bindings, and version info."
    ),
    {'type': 'object',
     'properties': {'workflow_id': {'type': 'string', 'description': 'Workflow ID'}},
     'required': ['workflow_id']},
)
def get_workflow(client: JarvisClient, args: dict[str, Any]) -> Any:
    graph = client.workflow_graph(args["workflow_id"])
    wf = graph.workflow
    return {
        "id":          wf.id,
        "name":        wf.name,
        "description": wf.description,
        "status":      wf.status,
        "version":     graph.version,
        "nodes": [
            {"node_key": n.node_key, "node_type": n.node_type, "agent_id": n.agent_id}
            for n in graph.nodes
        ],
        "edges": [
            {"source": e.source_node_key, "target": e.target_node_key, "condition": e.condition_expression}
            for e in graph.edges
        ],
        "agent_bindings": [{"agent_id": b.agent_id, "role": b.role} for b in graph.agent_bindings],
    }


@tool(
    "jarvis_create_workflow",
    (
        "Create a new named multi-agent workflow. Define nodes (agent/human_approval/tool), directed "
        "edges, and agent bindings. Node types: 'agent', 'human_approval', 'tool'. Edges can have "
        "condition_expression (Python bool expr, e.g. \"results.get('plan') != ''\"). The first node in the"
        " nodes array is the entry point."
    ),
    {'type': 'object',
     'properties': {'name': {'type': 'string', 'description': 'Workflow name'},
                    'description': {'type': 'string', 'description': 'Workflow description'},
                    'nodes': {'type': 'array',
                              'description': 'Ordered list of workflow nodes',
                              'items': {'type': 'object',
                                        'properties': {'node_key': {'type': 'string'},
                                                       'node_type': {'type': 'string',
                                                                     'enum': ['agent',
                                                                              'human_approval',
                                                                              'tool']},
                                                       'agent_id': {'type': 'string'},
                                                       'prompt_overlay': {'type': 'string'}},
                                        'required': ['node_key', 'node_type']}},
                    'edges': {'type': 'array',
                              'description': 'Directed edges between nodes',
                              'items': {'type': 'object',
                                        'properties': {'source_node_key': {'type': 'string'},
                                                       'target_node_key': {'type': 'string'},
                                                       'condition_expression': {'type': 'string'}},
                                        'required': ['source_node_key', 'target_node_key']}},
                    'agent_bindings': {'type': 'array',
                                       'description': 'Agent role bindings for the workflow',
                                       'items': {'type': 'object',
                                                 'properties': {'agent_id': {'type': 'string'},
                                                                'role': {'type': 'string'},
                                                                'prompt_overlay': {'type': 'string'}},
                                                 'required': ['agent_id', 'role']}}},
     'required': ['name', 'nodes', 'edges', 'agent_bindings']},
)
def create_workflow(client: JarvisClient, args: dict[str, Any]) -> Any:
    version = WorkflowVersionCreate(
        nodes=[
            WorkflowNodeCreate(
                node_key       = n["node_key"],
                node_type      = n.get("node_type", "agent"),
                agent_id       = n.get("agent_id"),
                prompt_overlay = n.get("prompt_overlay"),
            )
            for n in args.get("nodes", [])
        ],
        edges=[
            WorkflowEdgeCreate(
                source_node_key      = e["source_node_key"],
                target_node_key      = e["target_node_key"],
                condition_expression = e.get("condition_expression"),
            )
            for e in args.get("edges", [])
        ],
        agent_bindings=[
            WorkflowAgentBindingCreate(agent_id=b["agent_id"], role=b["role"], prompt_overlay=b.get("prompt_overlay"))
            for b in args.get("agent_bindings", [])
        ],
    )
    wf = client.create_workflow(
        WorkflowCreate(name=args["name"], description=args.get("description"), initial_version=version)
    )
    return {"id": wf.id, "name": wf.name, "status": wf.status, "active_version_id": wf.active_version_id}


@tool(
    "jarvis_execute_workflow",
    (
        "Trigger a multi-agent dynamic workflow (e.g. Planner → Coder → Reviewer). Supports optional "
        "project context injection."
    ),
    {'type': 'object',
     'properties': {'workflow_id': {'type': 'string', 'description': 'The ID of the workflow to execute'},
                    'task': {'type': 'string', 'description': 'The overall task specification'},
                    'project_id': {'type': 'string',
                                   'description': 'Optional project ID for context injection'}},
     'required': ['workflow_id', 'task']},
)
def execute_workflow(client: JarvisClient, args: dict[str, Any]) -> Any:
    run = client.run_workflow(workflow_id=args["workflow_id"], task=args["task"], project_id=args.get("project_id"))
    return {
        "execution_id": run.id,
        "status":       run.status,
        "output_data":  run.output_data,
        "total_tokens": run.total_tokens,
        "execution_ms": run.execution_time_ms,
    }


@tool(
    "jarvis_list_pending_approvals",
    (
        "List all Human-in-the-Loop approval requests currently waiting for a decision."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_pending_approvals(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "approval_id":  a.id,
            "execution_id": a.execution_id,
            "node_key":     a.node_key,
            "request_type": a.request_type,
            "tool_name":    a.tool_name,
            # What a connector action will send or save is for the owner's screen, not a model.
            "tool_args":    a.tool_args if a.request_type != "CONNECTOR_ACTION" else "(shown on the Jarvis desktop)",
            "created_at":   str(a.created_at),
        }
        for a in client.pending_approvals()
    ]


@tool(
    "jarvis_list_connectors",
    (
        "List Jarvis's connectors (volume, media, calendar, email, hand-offs), their state and actions. "
        "Actions marked private keep their results on the user's own screen."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_connectors(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "id": c.id,
            "name": c.name,
            "state": c.state,
            "actions": [
                {"name": a.name, "description": a.description, "needs_confirmation": a.effect != "none",
                 "private": a.private, "input_schema": a.input_schema}
                for a in c.actions
            ],
        }
        for c in client.connectors()
    ]


@tool(
    "jarvis_run_connector_action",
    (
        "Run one connector action by name (see jarvis_list_connectors). Anything that spends money, sends a "
        "message or can't be undone returns status 'waiting' until the user confirms it on the Jarvis desktop."
    ),
    {'type': 'object',
     'properties': {'name': {'type': 'string', 'description': 'The action name'},
                    'args': {'type': 'object', 'description': 'Its arguments, matching its input_schema'}},
     'required': ['name']},
)
def run_connector_action(client: JarvisClient, args: dict[str, Any]) -> Any:
    done = client.run_connector(args["name"], args.get("args") or {}, source="mcp")
    result: dict[str, Any] = {"status": done.status, "text": done.text}
    if not done.private:
        result["items"] = [item.model_dump(mode="json") for item in done.items]
        result["link"] = done.link
    return result


@tool(
    "jarvis_submit_approval_decision",
    (
        "Approve or reject a paused Human-in-the-Loop workflow execution."
    ),
    {'type': 'object',
     'properties': {'execution_id': {'type': 'string', 'description': 'The execution ID'},
                    'approval_id': {'type': 'string', 'description': 'The approval request ID'},
                    'decision': {'type': 'string',
                                 'enum': ['APPROVED', 'REJECTED'],
                                 'description': 'Decision'},
                    'feedback': {'type': 'string', 'description': 'Optional reviewer feedback'}},
     'required': ['execution_id', 'approval_id', 'decision']},
)
def submit_approval_decision(client: JarvisClient, args: dict[str, Any]) -> Any:
    run = client.decide_approval(
        execution_id = args["execution_id"],
        approval_id  = args["approval_id"],
        decision     = args["decision"],
        feedback     = args.get("feedback"),
    )
    result: dict[str, Any] = {"execution_id": run.id, "status": run.status, "output_data": run.output_data}
    if run.parent_execution_id:
        try:
            parent = client.get_execution(run.parent_execution_id)
            result["parent_execution"] = {"execution_id": parent.id, "status": parent.status}
        except ApiError as exc:
            if exc.status_code != 404:
                raise
    return result


@tool(
    "jarvis_list_projects",
    (
        "List all long-lived Project Workspaces with id, name, objective, repository, status, and "
        "task/document counts."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_projects(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "id":         p.id,
            "name":       p.name,
            "objective":  p.objective,
            "repository": p.repository,
            "status":     p.status,
            "task_count": len(p.project_tasks or []),
            "doc_count":  len(p.project_documents or []),
        }
        for p in client.list_projects()
    ]


@tool(
    "jarvis_create_project",
    (
        "Create a new Project Workspace with an objective, description, optional repository URL, and "
        "initial structured context."
    ),
    {'type': 'object',
     'properties': {'name': {'type': 'string', 'description': 'Project name'},
                    'objective': {'type': 'string', 'description': 'High-level project objective'},
                    'description': {'type': 'string', 'description': 'Detailed description'},
                    'repository': {'type': 'string', 'description': 'Optional repository URL'},
                    'structured_context': {'type': 'object',
                                           'description': 'Key-value context pairs injected into agent '
                                                          'prompts'}},
     'required': ['name']},
)
def create_project(client: JarvisClient, args: dict[str, Any]) -> Any:
    project = client.create_project(ProjectCreate(
        name               = args["name"],
        objective          = args.get("objective"),
        description        = args.get("description"),
        repository         = args.get("repository"),
        structured_context = args.get("structured_context", {}),
    ))
    return {"id": project.id, "name": project.name, "objective": project.objective, "status": project.status}


@tool(
    "jarvis_get_project",
    (
        "Get full project details including all tasks, documents, and structured context."
    ),
    {'type': 'object',
     'properties': {'project_id': {'type': 'string', 'description': 'Project ID'}},
     'required': ['project_id']},
)
def get_project(client: JarvisClient, args: dict[str, Any]) -> Any:
    project = client.get_project(args["project_id"])
    conversations = client.project_conversations(project.id)
    return {
        "id":                 project.id,
        "name":               project.name,
        "objective":          project.objective,
        "description":        project.description,
        "repository":         project.repository,
        "status":             project.status,
        "structured_context": project.structured_context,
        "project_tasks":      project.project_tasks,
        "project_documents":  project.project_documents,
        "conversation_count": len(conversations),
    }


@tool(
    "jarvis_add_project_task",
    (
        "Append a task item to a project's task list."
    ),
    {'type': 'object',
     'properties': {'project_id': {'type': 'string', 'description': 'Project ID'},
                    'title': {'type': 'string', 'description': 'Task title'},
                    'description': {'type': 'string', 'description': 'Task description'},
                    'status': {'type': 'string',
                               'description': 'Task status: pending, in_progress, done',
                               'default': 'pending'},
                    'priority': {'type': 'string',
                                 'description': 'Priority: low, medium, high',
                                 'default': 'medium'}},
     'required': ['project_id', 'title']},
)
def add_project_task(client: JarvisClient, args: dict[str, Any]) -> Any:
    task = {
        "title":       args["title"],
        "description": args.get("description", ""),
        "status":      args.get("status", "pending"),
        "priority":    args.get("priority", "medium"),
    }
    project = client.add_project_task(args["project_id"], task)
    return {"project_id": project.id, "task_count": len(project.project_tasks or []), "added_task": task}


@tool(
    "jarvis_list_conversations",
    (
        "List conversations. Optionally filter by project_id."
    ),
    {'type': 'object',
     'properties': {'project_id': {'type': 'string', 'description': 'Optional project ID to filter by'},
                    'limit': {'type': 'integer',
                              'description': 'Max conversations to return (default 20)'}},
     'required': []},
)
def list_conversations(client: JarvisClient, args: dict[str, Any]) -> Any:
    conversations = client.list_conversations(project_id=args.get("project_id"), limit=args.get("limit", 20))
    return [
        {
            "id":         c.id,
            "title":      c.title,
            "project_id": c.project_id,
            "status":     c.status,
            "created_at": str(c.created_at),
        }
        for c in conversations
    ]


@tool(
    "jarvis_create_conversation",
    (
        "Create a new conversation thread, optionally linked to a project."
    ),
    {'type': 'object',
     'properties': {'title': {'type': 'string', 'description': 'Conversation title'},
                    'project_id': {'type': 'string', 'description': 'Optional project to attach to'},
                    'initial_message': {'type': 'string',
                                        'description': 'Optional first user message content'}},
     'required': []},
)
def create_conversation(client: JarvisClient, args: dict[str, Any]) -> Any:
    first = args.get("initial_message")
    conv = client.create_conversation(ConversationCreate(
        title           = args.get("title", "New Conversation"),
        project_id      = args.get("project_id"),
        initial_message = MessageCreate(role="user", content=first) if first else None,
    ))
    return {"id": conv.id, "title": conv.title, "project_id": conv.project_id, "status": conv.status}


@tool(
    "jarvis_get_conversation_messages",
    (
        "Fetch message history for a conversation."
    ),
    {'type': 'object',
     'properties': {'conversation_id': {'type': 'string', 'description': 'Conversation ID'},
                    'limit': {'type': 'integer', 'description': 'Max messages to return (default 50)'}},
     'required': ['conversation_id']},
)
def get_conversation_messages(client: JarvisClient, args: dict[str, Any]) -> Any:
    messages = client.conversation_messages(args["conversation_id"], limit=args.get("limit", 50))
    return [
        {"id": m.id, "role": m.role, "content": m.content, "created_at": str(m.created_at)}
        for m in messages
    ]


@tool(
    "jarvis_list_schedules",
    (
        "List all recurring agent schedules with name, expression, next_run_at, last_run_at, enabled "
        "status."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def list_schedules(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "id":                  s.id,
            "name":                s.name,
            "agent_id":            s.agent_id,
            "project_id":          s.project_id,
            "schedule_expression": s.schedule_expression,
            "enabled":             s.enabled,
            "next_run_at":         str(s.next_run_at),
            "last_run_at":         str(s.last_run_at),
            "task_input":          s.task_input,
        }
        for s in client.list_schedules()
    ]


@tool(
    "jarvis_create_schedule",
    (
        "Create a recurring schedule that enqueues an agent task automatically. schedule_expression "
        "formats: 'interval:3600' (every N seconds) or 'cron:0 9 * * *'. task_input must include a 'task'"
        " key."
    ),
    {'type': 'object',
     'properties': {'name': {'type': 'string', 'description': 'Schedule name'},
                    'agent_id': {'type': 'string', 'description': 'Agent ID to run'},
                    'schedule_expression': {'type': 'string',
                                            'description': "e.g. 'interval:3600' or 'cron:0 9 * * *'"},
                    'task_input': {'type': 'object',
                                   'description': "Must include {'task': '...'} and optional "
                                                  'override_config'},
                    'project_id': {'type': 'string', 'description': 'Optional project ID'},
                    'enabled': {'type': 'boolean', 'description': 'Enable immediately (default true)'}},
     'required': ['name', 'agent_id', 'schedule_expression', 'task_input']},
)
def create_schedule(client: JarvisClient, args: dict[str, Any]) -> Any:
    sched = client.create_schedule(ScheduleCreate(
        name                = args["name"],
        agent_id            = args["agent_id"],
        project_id          = args.get("project_id"),
        schedule_expression = args["schedule_expression"],
        task_input          = args["task_input"],
        enabled             = args.get("enabled", True),
    ))
    return {
        "id":                  sched.id,
        "name":                sched.name,
        "schedule_expression": sched.schedule_expression,
        "next_run_at":         str(sched.next_run_at),
        "enabled":             sched.enabled,
    }


@tool(
    "jarvis_evaluate_schedules",
    (
        "Manually trigger schedule evaluation — fires any overdue schedules and enqueues their jobs. "
        "Returns list of triggered schedule-job pairs."
    ),
    {'type': 'object', 'properties': {}, 'required': []},
)
def evaluate_schedules(client: JarvisClient, args: dict[str, Any]) -> Any:
    triggered = client.evaluate_schedules()
    return {"triggered_count": len(triggered), "triggered": triggered}


@tool(
    "jarvis_get_schedule",
    (
        "Get a single schedule by ID with full configuration."
    ),
    {'type': 'object',
     'properties': {'schedule_id': {'type': 'string', 'description': 'Schedule ID'}},
     'required': ['schedule_id']},
)
def get_schedule(client: JarvisClient, args: dict[str, Any]) -> Any:
    sched = client.get_schedule(args["schedule_id"])
    return {
        "id":                  sched.id,
        "name":                sched.name,
        "agent_id":            sched.agent_id,
        "project_id":          sched.project_id,
        "schedule_expression": sched.schedule_expression,
        "timezone":            sched.timezone,
        "enabled":             sched.enabled,
        "next_run_at":         str(sched.next_run_at),
        "last_run_at":         str(sched.last_run_at),
        "task_input":          sched.task_input,
    }


@tool(
    "jarvis_query_memory",
    (
        "Query curated persistent memory rules across global, agent, or project scopes using keyword "
        "search."
    ),
    {'type': 'object',
     'properties': {'query': {'type': 'string', 'description': 'Keyword search query'},
                    'scopes': {'type': 'array',
                               'items': {'type': 'string'},
                               'description': 'Scopes: global, agent, project'}},
     'required': ['query']},
)
def query_memory(client: JarvisClient, args: dict[str, Any]) -> Any:
    return client.search_memory(query=args["query"], scopes=args.get("scopes") or list(MEMORY_SCOPES))


@tool(
    "jarvis_propose_memory",
    (
        "Persist a new memory rule or architectural invariant into MySQL state."
    ),
    {'type': 'object',
     'properties': {'scope': {'type': 'string',
                              'enum': ['global', 'agent', 'project'],
                              'description': 'Memory scope'},
                    'category': {'type': 'string', 'description': 'Category e.g. preference, architecture'},
                    'key': {'type': 'string', 'description': 'Unique key name'},
                    'content': {'type': 'string', 'description': 'Memory text content'},
                    'importance': {'type': 'number', 'description': 'Importance weight 0.0–1.0'},
                    'target_id': {'type': 'string',
                                  'description': 'Agent or Project ID if scope is agent/project'}},
     'required': ['scope', 'category', 'key', 'content']},
)
def propose_memory(client: JarvisClient, args: dict[str, Any]) -> Any:
    return client.propose_memory(MemoryCandidateCreate(
        scope      = args["scope"],
        category   = args["category"],
        key        = args["key"],
        content    = args["content"],
        importance = args.get("importance", 1.0),
        target_id  = args.get("target_id"),
    ))


@tool(
    "jarvis_get_full_memory",
    (
        "Dump all memory items for a given scope. For agent/project scope supply the corresponding "
        "target_id."
    ),
    {'type': 'object',
     'properties': {'scope': {'type': 'string',
                              'enum': ['global', 'agent', 'project'],
                              'description': 'Memory scope'},
                    'target_id': {'type': 'string',
                                  'description': 'Agent ID or Project ID (required for agent/project '
                                                 'scope)'},
                    'min_importance': {'type': 'number',
                                       'description': 'Minimum importance threshold (default 0.0)'}},
     'required': ['scope']},
)
def get_full_memory(client: JarvisClient, args: dict[str, Any]) -> Any:
    scope = args["scope"]
    target_id = args.get("target_id")
    results = client.memory_context(
        scopes         = [scope],
        agent_id       = target_id if scope == "agent" else None,
        project_id     = target_id if scope == "project" else None,
        min_importance = args.get("min_importance", 0.0),
    )
    records = results.get(scope, [])
    return {"scope": scope, "records": records, "count": len(records)}


@tool(
    "jarvis_apply_memory_decay",
    (
        "Apply an importance decay factor to all memory records. Records that fall below "
        "MEMORY_EVICTION_THRESHOLD are deleted. Returns counts of records decayed and evicted."
    ),
    {'type': 'object',
     'properties': {'decay_factor': {'type': 'number',
                                     'description': 'Multiplicative decay factor 0.0–1.0 (default 0.9)'}},
     'required': []},
)
def apply_memory_decay(client: JarvisClient, args: dict[str, Any]) -> Any:
    decay_factor = args.get("decay_factor", 0.9)
    updated, evicted = client.decay_memory(decay_factor=decay_factor)
    return {"decay_factor": decay_factor, "records_updated": updated, "records_evicted": evicted}


@tool(
    "jarvis_submit_background_job",
    (
        "Enqueue an asynchronous background task or workflow to run on worker threads."
    ),
    {'type': 'object',
     'properties': {'task': {'type': 'string', 'description': 'Task description'},
                    'agent_id': {'type': 'string', 'description': 'Optional Agent ID'},
                    'workflow_id': {'type': 'string', 'description': 'Optional Workflow ID'},
                    'project_id': {'type': 'string', 'description': 'Optional Project ID'},
                    'priority': {'type': 'integer', 'description': 'Priority weight 0–10 (default 0)'}},
     'required': ['task']},
)
def submit_background_job(client: JarvisClient, args: dict[str, Any]) -> Any:
    job = client.submit_job(JobCreate(
        task        = args["task"],
        agent_id    = args.get("agent_id"),
        workflow_id = args.get("workflow_id"),
        project_id  = args.get("project_id"),
        priority    = args.get("priority", 0),
    ))
    # The service's embedded worker runs the job; no separate worker process is started.
    return {
        "job_id":           job.id,
        "status":           job.status,
        "queue_message_id": job.queue_message_id,
        "worker_spawned":   False,
        "worker_pid":       None,
    }


@tool(
    "jarvis_list_jobs",
    (
        "List recent background jobs. Optionally filter by status (PENDING, QUEUED, COMPLETED, FAILED, "
        "CANCELLED)."
    ),
    {'type': 'object',
     'properties': {'status': {'type': 'string', 'description': 'Filter by job status'},
                    'limit': {'type': 'integer', 'description': 'Max records (default 20)'}},
     'required': []},
)
def list_jobs(client: JarvisClient, args: dict[str, Any]) -> Any:
    jobs = client.list_jobs(status=args.get("status"), limit=args.get("limit", 20))
    return [
        {
            "id":         j.id,
            "job_type":   j.job_type,
            "status":     j.status,
            "priority":   j.priority,
            "attempts":   j.attempts,
            "created_at": str(j.created_at),
        }
        for j in jobs
    ]


@tool(
    "jarvis_get_job",
    (
        "Get a single job by ID including its attempt history (latency, errors, retries)."
    ),
    {'type': 'object',
     'properties': {'job_id': {'type': 'string', 'description': 'Job ID'}},
     'required': ['job_id']},
)
def get_job(client: JarvisClient, args: dict[str, Any]) -> Any:
    job = client.get_job(args["job_id"])
    return {
        "id":           job.id,
        "job_type":     job.job_type,
        "status":       job.status,
        "priority":     job.priority,
        "attempts":     job.attempts,
        "max_attempts": job.max_attempts,
        "error":        job.error,
        "metadata":     job.metadata_info,
        "created_at":   str(job.created_at),
        "completed_at": str(job.completed_at) if job.completed_at else None,
        "attempt_history": [
            {
                "attempt_number": a.attempt_number,
                "status":         a.status,
                "latency_ms":     a.execution_latency_ms,
                "error_message":  a.error_message,
            }
            for a in job.attempts_history or []
        ],
    }


@tool(
    "jarvis_cancel_job",
    (
        "Cancel a queued or running background job. Marks it CANCELLED and dead-letters its queue "
        "message."
    ),
    {'type': 'object',
     'properties': {'job_id': {'type': 'string', 'description': 'Job ID to cancel'}},
     'required': ['job_id']},
)
def cancel_job(client: JarvisClient, args: dict[str, Any]) -> Any:
    job = client.cancel_job(args["job_id"])
    return {"job_id": job.id, "status": job.status}


@tool(
    "jarvis_list_settings",
    (
        "List all platform application settings. Optionally filter by category."
    ),
    {'type': 'object',
     'properties': {'category': {'type': 'string',
                                 'description': "Optional category filter e.g. 'general', 'llm', "
                                                "'security'"}},
     'required': []},
)
def list_settings(client: JarvisClient, args: dict[str, Any]) -> Any:
    return [
        {
            "key":         s.key,
            "value":       s.value if not s.is_secret else "***",
            "category":    s.category,
            "data_type":   s.data_type,
            "description": s.description,
        }
        for s in client.list_settings(category=args.get("category"))
    ]


@tool(
    "jarvis_set_setting",
    (
        "Create or update a platform application setting."
    ),
    {'type': 'object',
     'properties': {'key': {'type': 'string', 'description': 'Setting key'},
                    'value': {'type': 'string', 'description': 'Setting value (always string)'},
                    'category': {'type': 'string',
                                 'description': "Category e.g. 'general', 'llm'",
                                 'default': 'general'},
                    'data_type': {'type': 'string',
                                  'description': 'Data type: string, integer, float, boolean',
                                  'default': 'string'},
                    'description': {'type': 'string', 'description': 'Human-readable description'}},
     'required': ['key', 'value']},
)
def set_setting(client: JarvisClient, args: dict[str, Any]) -> Any:
    setting = client.set_setting(AppSettingCreate(
        key         = args["key"],
        value       = args["value"],
        category    = args.get("category", "general"),
        data_type   = args.get("data_type", "string"),
        description = args.get("description"),
    ))
    return {"id": setting.id, "key": setting.key, "value": setting.value, "category": setting.category}


@tool(
    "jarvis_query_audit_logs",
    (
        "Query security audit logs — tool permission evaluations (ALLOW, DENY, REVIEW), actor, agent, and"
        " tool filters."
    ),
    {'type': 'object',
     'properties': {'decision': {'type': 'string',
                                 'enum': ['ALLOW', 'DENY', 'REVIEW'],
                                 'description': 'Filter by decision'},
                    'agent_id': {'type': 'string', 'description': 'Filter by agent ID'},
                    'tool_name': {'type': 'string', 'description': 'Filter by tool name'},
                    'limit': {'type': 'integer', 'description': 'Max records (default 20)'}},
     'required': []},
)
def query_audit_logs(client: JarvisClient, args: dict[str, Any]) -> Any:
    events = client.audit_events(
        decision  = args.get("decision"),
        agent_id  = args.get("agent_id"),
        tool_name = args.get("tool_name"),
        limit     = args.get("limit", 20),
    )
    return [
        {
            "id":        e["id"],
            "actor":     e["actor"],
            "action":    e["action"],
            "tool_name": e["tool_name"],
            "agent_id":  e["agent_id"],
            "decision":  e["decision"],
            "timestamp": _iso(e["timestamp"]),
        }
        for e in events
    ]
