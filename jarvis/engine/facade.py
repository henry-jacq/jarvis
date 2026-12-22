"""The Jarvis facade: the one API every surface uses.

REST routers, MCP tools and CLI commands are thin adapters over `Jarvis`; none of
them builds services or runs executors directly. A `Jarvis` wraps one database
session, the same lifetime a request or a tool call has:

    with Jarvis.open() as jarvis:          # scripts, MCP tools
        jarvis.run_task("Summarise the repo")

    def endpoint(jarvis: Jarvis = Depends(get_jarvis)): ...   # REST

Methods return ORM objects while the session is open; a missing record raises
`NotFound`, invalid input raises `ValueError` (as the services do). Live changes
are published as domain events on `Jarvis.bus` after each commit
(see `jarvis.engine.domain_events`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any, TypeVar

from pydantic import JsonValue
from sqlalchemy.orm import Session

from jarvis.engine import domain_events
from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.agents.executor import SimpleAgentExecutor
from jarvis.engine.connectors import registry as connector_registry
from jarvis.engine.connectors.base import Connector, ConnectorError
from jarvis.engine.connectors.service import REQUEST_TYPE as CONNECTOR_ACTION
from jarvis.engine.connectors.service import ConnectorService
from jarvis.engine.conversations.conversation_service import ConversationService
from jarvis.engine.jobs.job_manager import JobManager
from jarvis.engine.jobs.queue_service import QueueService
from jarvis.engine.jobs.scheduler_service import SchedulerService
from jarvis.engine.jobs.worker_manager import WorkerManager
from jarvis.engine.memory.memory_manager import MemoryManager
from jarvis.engine.models.agents import Agent, AgentVersion
from jarvis.engine.models.conversations import Conversation, Message
from jarvis.engine.models.executions import Execution, ExecutionApprovalRequest, ExecutionEvent
from jarvis.engine.models.jobs import Job, JobAttempt, Schedule
from jarvis.engine.models.projects import Project
from jarvis.engine.models.queue import QueueMessage
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.models.settings import AppSetting
from jarvis.engine.models.tools import Tool
from jarvis.engine.models.worker import WorkerProcess
from jarvis.engine.models.workflows import ExecutionCheckpoint, Workflow, WorkflowVersion
from jarvis.engine.policy.confirm import CONFIRM_TOKENS, ConfirmationRequired, check_pairing_proof
from jarvis.engine.models.memory import AgentMemory, GlobalMemory, ProjectMemory
from jarvis.engine.policy.effects import is_on_screen_only
from jarvis.engine.projects.project_service import ProjectService
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.schemas.assistant import UsageSummary, UtteranceAccepted
from jarvis.engine.schemas.connector import (
    ConnectorActionResponse,
    ConnectorActivity,
    ConnectorInfo,
    ConnectorSignIn,
)
from jarvis.engine.schemas.conversation import ConversationCreate, MessageCreate, ProjectSuggestionResponse
from jarvis.engine.schemas.job import JobCreate
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.schemas.project import ProjectCreate
from jarvis.engine.schemas.queue import QueueMessageCreate
from jarvis.engine.schemas.schedule import ScheduleCreate
from jarvis.engine.schemas.setting import AppSettingCreate
from jarvis.engine.schemas.workflow import WorkflowCreate, WorkflowVersionCreate
from jarvis.engine.settings.settings_service import SettingsService
from jarvis.engine.workflows.workflow_executor import StaticWorkflowExecutor
from jarvis.engine.workflows.workflow_service import WorkflowService
from jarvis.kernel.bus import EventBus, Subscription
from jarvis.kernel.db import SessionLocal
from jarvis.kernel.events import Event

T = TypeVar("T")
E = TypeVar("E", bound=Event)

MEMORY_SCOPES = ("global", "agent", "project")


class NotFound(LookupError):
    """The requested record does not exist."""

    def __init__(self, kind: str, key: str) -> None:
        super().__init__(f"{kind} '{key}' not found.")
        self.kind = kind
        self.key = key


def _found(value: T | None, kind: str, key: str) -> T:
    if value is None:
        raise NotFound(kind, key)
    return value


class Jarvis:
    def __init__(self, db: Session, bus: EventBus | None = None) -> None:
        self.db = db
        self.bus = bus or domain_events.bus

    @classmethod
    @contextmanager
    def open(cls) -> Iterator[Jarvis]:
        """A facade over a fresh session, closed on exit."""
        db = SessionLocal()
        try:
            yield cls(db)
        finally:
            db.close()

    def subscribe(self, event_type: type[E], handler: Callable[[E], Any]) -> Subscription:
        """Receive domain events (published after each commit) on the engine bus."""
        return self.bus.subscribe(event_type, handler)

    # ── system ──────────────────────────────────────────────────────────────

    def status(self) -> dict[str, Any]:
        """Counts across the platform, for dashboards and `jarvis_get_system_status`."""
        jobs = self.list_jobs()
        workers = WorkerManager(self.db).get_worker_summary()
        return {
            "agents": len(self.list_agents()),
            "workflows": len(self.list_workflows()),
            "projects": len(self.list_projects()),
            "active_schedules": sum(1 for s in self.list_schedules() if s.enabled),
            "total_jobs": len(jobs),
            "pending_jobs": sum(1 for j in jobs if j.status in ("PENDING", "QUEUED")),
            "pending_approvals": len(self.pending_approvals()),
            "queue": self.queue_status(),
            "workers": workers,
        }

    def list_workers(self) -> list[WorkerProcess]:
        return self.db.query(WorkerProcess).order_by(WorkerProcess.started_at.desc()).all()

    def ensure_worker(self) -> WorkerProcess | None:
        """Start a background worker process if none is alive; returns the new one, if any."""
        return WorkerManager(self.db).ensure_worker_running()

    # ── agents ──────────────────────────────────────────────────────────────

    def list_agents(self) -> list[Agent]:
        return AgentService(self.db).list_agents()

    def get_agent(self, agent_id: str) -> Agent:
        return _found(AgentService(self.db).get_agent(agent_id), "Agent", agent_id)

    def active_agent_version(self, agent: Agent) -> AgentVersion | None:
        return AgentService(self.db).get_active_version(agent)

    def create_agent(self, payload: AgentCreate) -> Agent:
        return AgentService(self.db).create_agent(payload)

    def publish_agent_version(self, agent_id: str, payload: AgentVersionCreate) -> AgentVersion:
        self.get_agent(agent_id)
        return AgentService(self.db).publish_new_version(agent_id, payload)

    # ── executions ──────────────────────────────────────────────────────────

    def run_task(
        self,
        task: str,
        agent_id: str | None = None,
        project_id: str | None = None,
        override_config: dict[str, Any] | None = None,
    ) -> Execution:
        """Run `task` with an agent (the first one if none is given) and wait for the result."""
        if not agent_id:
            agents = self.list_agents()
            if not agents:
                raise ValueError("No agent found in system. Create one first.")
            agent_id = agents[0].id
        return SimpleAgentExecutor(self.db).execute(
            task=task, agent_id=agent_id, project_id=project_id, override_config=override_config
        )

    def list_executions(self, status: str | None = None, type: str | None = None, limit: int | None = None) -> list[Execution]:
        query = self.db.query(Execution)
        if status:
            query = query.filter(Execution.status == status)
        if type:
            query = query.filter(Execution.type == type)
        query = query.order_by(Execution.created_at.desc())
        return query.limit(limit).all() if limit is not None else query.all()

    def get_execution(self, execution_id: str) -> Execution:
        execution = self.db.query(Execution).filter(Execution.id == execution_id).first()
        return _found(execution, "Execution", execution_id)

    def execution_events(self, execution_id: str) -> list[ExecutionEvent]:
        return (
            self.db.query(ExecutionEvent)
            .filter(ExecutionEvent.execution_id == execution_id)
            .order_by(ExecutionEvent.timestamp.asc())
            .all()
        )

    def execution_checkpoints(self, execution_id: str) -> list[ExecutionCheckpoint]:
        return WorkflowService(self.db).get_execution_checkpoints(execution_id)

    # ── workflows ───────────────────────────────────────────────────────────

    def list_workflows(self) -> list[Workflow]:
        return WorkflowService(self.db).list_workflows()

    def get_workflow(self, workflow_id: str) -> Workflow:
        return _found(WorkflowService(self.db).get_workflow(workflow_id), "Workflow", workflow_id)

    def workflow_graph(self, workflow_id: str) -> tuple[Workflow, WorkflowVersion | None, dict[str, Any]]:
        """The workflow, its active version, and that version's nodes, edges and bindings."""
        service = WorkflowService(self.db)
        workflow = self.get_workflow(workflow_id)
        version = service.get_active_version(workflow.id)
        return workflow, version, service.get_version_details(version.id) if version else {}

    def create_workflow(self, payload: WorkflowCreate) -> Workflow:
        return WorkflowService(self.db).create_workflow(payload)

    def publish_workflow_version(self, workflow_id: str, payload: WorkflowVersionCreate) -> WorkflowVersion:
        self.get_workflow(workflow_id)
        return WorkflowService(self.db).publish_version(workflow_id, payload)

    def run_workflow(
        self,
        workflow_id: str,
        task: str,
        project_id: str | None = None,
        override_config: dict[str, Any] | None = None,
    ) -> Execution:
        return StaticWorkflowExecutor(self.db).execute(
            workflow_id=workflow_id, task=task, project_id=project_id, override_config=override_config
        )

    # ── approvals ───────────────────────────────────────────────────────────

    def pending_approvals(self) -> list[ExecutionApprovalRequest]:
        return WorkflowService(self.db).list_pending_approvals()

    def get_approval(self, approval_id: str) -> ExecutionApprovalRequest:
        approval = WorkflowService(self.db).get_approval_request(approval_id)
        return _found(approval, "Approval", approval_id)

    def approval_is_on_screen_only(self, approval: ExecutionApprovalRequest) -> bool:
        """Flagged when requested, or the gated tool's effect says so now (labels can only tighten)."""
        return bool(approval.on_screen_only) or is_on_screen_only(self.db, approval.tool_name)

    def mint_confirm_token(self, approval_id: str, pairing_proof: str | None) -> str:
        """Issue a ConfirmToken for an on-screen-only approval; only the paired desktop can ask."""
        approval = self.get_approval(approval_id)
        if not check_pairing_proof(approval_id, pairing_proof):
            raise ConfirmationRequired("Only the paired Jarvis desktop can confirm this action.")
        self.expire_approvals()
        if approval.status != "PENDING":
            raise ValueError(f"Approval '{approval_id}' was already resolved ({approval.status}).")
        if not self.approval_is_on_screen_only(approval):
            raise ValueError(f"Approval '{approval_id}' does not need on-screen confirmation.")
        return CONFIRM_TOKENS.mint(approval_id)

    def decide_approval(
        self,
        execution_id: str,
        approval_id: str,
        decision: str,
        feedback: str | None = None,
        confirm_token: str | None = None,
    ) -> Execution:
        """Approve or reject a paused node or tool call and resume the execution.

        Approving an on-screen-only request (spending, messaging, irreversible) needs a
        ConfirmToken minted for it by the desktop confirmation sheet; rejecting never does.
        """
        approval = WorkflowService(self.db).get_approval_request(approval_id)
        connector_action = approval is not None and approval.request_type == CONNECTOR_ACTION
        confirmed = False
        if (
            approval is not None
            and (decision or "").upper() == "APPROVED"
            and (connector_action or self.approval_is_on_screen_only(approval))
        ):
            confirmed = CONFIRM_TOKENS.consume(approval_id, confirm_token)
            if not confirmed:
                raise ConfirmationRequired(
                    f"Approval '{approval_id}' spends money, sends a message or cannot be undone: "
                    "confirm it on the Jarvis desktop."
                )
        if connector_action:
            if approval.execution_id != execution_id:
                raise ValueError(f"Approval '{approval_id}' does not belong to execution '{execution_id}'.")
            return self._connectors().decide(approval, decision, feedback, confirmed=confirmed)
        return StaticWorkflowExecutor(self.db).resume_execution(
            execution_id=execution_id, approval_id=approval_id, decision=decision, feedback=feedback,
            confirmed=confirmed,
        )

    def expire_approvals(self) -> int:
        """Close connector requests nobody confirmed in time (the scheduler calls this too)."""
        return self._connectors().expire()

    # ── connectors ──────────────────────────────────────────────────────────

    def _connectors(self) -> ConnectorService:
        return ConnectorService(self.db, self.bus)

    @staticmethod
    def _connector(connector_id: str) -> type[Connector]:
        return _found(connector_registry.get_connector(connector_id), "Connector", connector_id)

    def connectors(self) -> list[ConnectorInfo]:
        """Every connector: its state, its actions, and the only hosts and sites it may reach."""
        return self._connectors().infos()

    def connector_activity(self, connector_id: str, limit: int = 20) -> list[ConnectorActivity]:
        """What a connector recently did and which hosts it contacted, newest first (never contents)."""
        return self._connectors().activity(self._connector(connector_id), limit)

    def connect_connector(self, connector_id: str) -> ConnectorSignIn:
        """Start signing in; returns the page to open. `ValueError` if it has no sign-in or can't start."""
        try:
            return self._connectors().connect(self._connector(connector_id))
        except ConnectorError as exc:
            raise ValueError(str(exc)) from exc

    def disconnect_connector(self, connector_id: str) -> ConnectorInfo:
        """Revoke and forget a connector's sign-in."""
        return self._connectors().disconnect(self._connector(connector_id))

    def run_connector_action(self, name: str, args: dict[str, JsonValue] | None = None, source: str = "rest",
                             conversation_id: str | None = None) -> ConnectorActionResponse:
        """Do something through a connector: the one path for the assistant, CLI, REST, MCP and agents.

        An action that spends, sends or can't be undone comes back as "waiting": it runs only once
        confirmed on the desktop. An unknown name raises `NotFound`; nothing is guessed.
        """
        tool = _found(connector_registry.find_tool(name), "Connector action", name)
        return self._connectors().run(tool, args or {}, source=source, conversation_id=conversation_id)

    # ── projects ────────────────────────────────────────────────────────────

    def list_projects(self) -> list[Project]:
        return ProjectService(self.db).list_projects()

    def get_project(self, project_id: str) -> Project:
        return _found(ProjectService(self.db).get_project(project_id), "Project", project_id)

    def create_project(self, payload: ProjectCreate) -> Project:
        return ProjectService(self.db).create_project(payload)

    def add_project_task(self, project_id: str, task: dict[str, Any]) -> Project:
        return ProjectService(self.db).add_project_task(project_id, task)

    def add_project_document(self, project_id: str, document: dict[str, Any]) -> Project:
        return ProjectService(self.db).add_project_document(project_id, document)

    def project_conversations(self, project_id: str) -> list[Conversation]:
        return ProjectService(self.db).list_attached_conversations(project_id)

    # ── conversations ───────────────────────────────────────────────────────

    def list_conversations(self, project_id: str | None = None, limit: int | None = None) -> list[Conversation]:
        query = self.db.query(Conversation)
        if project_id:
            query = query.filter(Conversation.project_id == project_id)
        query = query.order_by(Conversation.created_at.desc())
        return query.limit(limit).all() if limit is not None else query.all()

    def get_conversation(self, conversation_id: str) -> Conversation:
        service = ConversationService(self.db)
        return _found(service.get_conversation(conversation_id), "Conversation", conversation_id)

    def create_conversation(self, payload: ConversationCreate) -> Conversation:
        return ConversationService(self.db).create_conversation(payload)

    def conversation_messages(self, conversation_id: str, limit: int = 50) -> list[Message]:
        return ConversationService(self.db).get_messages(conversation_id, limit=limit)

    def add_message(self, conversation_id: str, payload: MessageCreate) -> Message:
        self.get_conversation(conversation_id)
        return ConversationService(self.db).add_message(conversation_id, payload)

    def attach_conversation(self, conversation_id: str, project_id: str) -> Conversation:
        return ConversationService(self.db).attach_to_project(conversation_id, project_id)

    def suggest_project(self, conversation_id: str) -> ProjectSuggestionResponse:
        return ConversationService(self.db).evaluate_project_suggestion(conversation_id)

    # ── schedules ───────────────────────────────────────────────────────────

    def list_schedules(self) -> list[Schedule]:
        return SchedulerService(self.db).list_schedules()

    def get_schedule(self, schedule_id: str) -> Schedule:
        return _found(SchedulerService(self.db).get_schedule(schedule_id), "Schedule", schedule_id)

    def create_schedule(self, payload: ScheduleCreate) -> Schedule:
        return SchedulerService(self.db).create_schedule(payload)

    def evaluate_schedules(self) -> list[dict[str, Any]]:
        """Queue a job for every schedule that is due; returns what was triggered."""
        return SchedulerService(self.db).evaluate_schedules()

    # ── memory ──────────────────────────────────────────────────────────────

    def propose_memory(self, candidate: MemoryCandidateCreate) -> dict[str, Any]:
        return MemoryManager(self.db).save_memory_candidate(candidate)

    def memory_context(
        self,
        scopes: list[str] | tuple[str, ...] = MEMORY_SCOPES,
        agent_id: str | None = None,
        project_id: str | None = None,
        min_importance: float = 0.0,
    ) -> dict[str, list[dict[str, Any]]]:
        return MemoryManager(self.db).get_memory_for_context(
            scopes=list(scopes), agent_id=agent_id, project_id=project_id, min_importance=min_importance
        )

    def forget_memory(self, key: str, scope: str = "global", target_id: str | None = None) -> bool:
        """Delete the memory stored under `key` in `scope` (agent and project scopes need
        `target_id`); returns False when there was none."""
        scope = (scope or "global").lower()
        key = key.strip()
        if scope == "global":
            query = self.db.query(GlobalMemory).filter(GlobalMemory.key == key)
        elif scope == "agent":
            if not target_id:
                raise ValueError("target_id (agent_id) required for agent-scoped memory.")
            query = self.db.query(AgentMemory).filter(AgentMemory.agent_id == target_id, AgentMemory.key == key)
        elif scope == "project":
            if not target_id:
                raise ValueError("target_id (project_id) required for project-scoped memory.")
            query = self.db.query(ProjectMemory).filter(ProjectMemory.project_id == target_id, ProjectMemory.key == key)
        else:
            raise ValueError(f"Unknown memory scope '{scope}'. Supported scopes: global, agent, project.")
        items = query.all()
        for item in items:
            self.db.delete(item)
        self.db.commit()
        return bool(items)

    def search_memory(self, query: str, scopes: list[str] | tuple[str, ...] = MEMORY_SCOPES) -> list[dict[str, Any]]:
        return MemoryManager(self.db).search_vector_stubs(query=query, scopes=list(scopes))

    def decay_memory(self, decay_factor: float = 0.9) -> tuple[int, int]:
        """Lower every memory's importance; returns (records updated, records evicted)."""
        manager = MemoryManager(self.db)
        updated = manager.apply_memory_decay(decay_factor=decay_factor)
        return updated, getattr(manager, "last_evicted_count", 0)

    # ── assistant ───────────────────────────────────────────────────────────

    def assistant_utterance(self, text: str, conversation_id: str | None = None,
                            source: str = "typed") -> UtteranceAccepted:
        """Take one utterance for the assistant. Returns at once; the reply streams as
        AssistantReply events on the bus with the returned reply_id (see jarvis.engine.assistant)."""
        from jarvis.engine.assistant.service import accept_utterance

        return accept_utterance(self, text, conversation_id, source)

    def assistant_usage(self) -> UsageSummary:
        """LLM spend today and this month (IST), per provider, with the monthly cap."""
        from jarvis.engine.assistant.usage import usage_summary

        return usage_summary(self.db)

    # ── jobs and queue ──────────────────────────────────────────────────────

    def submit_job(self, payload: JobCreate) -> Job:
        return JobManager(self.db).submit_job(payload)

    def list_jobs(self, status: str | None = None, limit: int | None = None) -> list[Job]:
        jobs = JobManager(self.db).list_jobs()
        if status:
            jobs = [job for job in jobs if job.status == status]
        return jobs[:limit] if limit is not None else jobs

    def get_job(self, job_id: str) -> Job:
        return _found(JobManager(self.db).get_job(job_id), "Job", job_id)

    def job_attempts(self, job_id: str) -> list[JobAttempt]:
        return JobManager(self.db).get_job_attempts(job_id)

    def cancel_job(self, job_id: str) -> Job:
        return JobManager(self.db).cancel_job(job_id)

    def enqueue(self, payload: QueueMessageCreate) -> QueueMessage:
        return QueueService(self.db).enqueue(payload)

    def queue_status(self) -> dict[str, Any]:
        return QueueService(self.db).get_queue_status()

    def queue_messages(self, status: str | None = None) -> list[QueueMessage]:
        query = self.db.query(QueueMessage)
        if status:
            query = query.filter(QueueMessage.status == status)
        return query.order_by(QueueMessage.created_at.desc()).all()

    # ── settings, tools, audit, LLM ─────────────────────────────────────────

    def list_settings(self, category: str | None = None) -> list[AppSetting]:
        return SettingsService(self.db).list_settings(category=category)

    def get_setting(self, key: str) -> AppSetting:
        return _found(SettingsService(self.db).get_setting(key), "Setting", key)

    def set_setting(self, payload: AppSettingCreate) -> AppSetting:
        return SettingsService(self.db).set_setting(payload)

    def list_tools(self) -> list[Tool]:
        return self.db.query(Tool).all()

    def get_tool(self, tool_id: str) -> Tool:
        return _found(self.db.query(Tool).filter(Tool.id == tool_id).first(), "Tool", tool_id)

    def audit_events(
        self,
        action: str | None = None,
        decision: str | None = None,
        execution_id: str | None = None,
        project_id: str | None = None,
        agent_id: str | None = None,
        tool_name: str | None = None,
        limit: int = 50,
    ) -> list[AuditEvent]:
        query = self.db.query(AuditEvent)
        for column, value in (
            (AuditEvent.action, action),
            (AuditEvent.decision, decision),
            (AuditEvent.execution_id, execution_id),
            (AuditEvent.project_id, project_id),
            (AuditEvent.agent_id, agent_id),
            (AuditEvent.tool_name, tool_name),
        ):
            if value:
                query = query.filter(column == value)
        return query.order_by(AuditEvent.timestamp.desc()).limit(limit).all()

    @staticmethod
    def llm_providers() -> dict[str, Any]:
        """Configured provider instances (API keys redacted) and the available provider types."""
        from jarvis.engine.llm import list_provider_types, list_providers

        return {"types": list_provider_types(), "providers": list_providers()}

    @staticmethod
    def reload_llm_providers() -> list[str]:
        from jarvis.engine.llm import list_providers, reload_providers

        reload_providers()
        return [p["name"] for p in list_providers()]
