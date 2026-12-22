"""Intent to action: each understood intent becomes facade calls and a one-line outcome.

The router calls only the `Jarvis` facade. Every outcome line comes from the persona's
templates. Work whose effect isn't "none" is never carried out here: it answers with the
persona's confirmation line and goes through the approval and ConfirmToken flow (the
desktop's confirmation sheet). Agent runs (`task.run`) already pass every tool
call through that flow, so a spending tool pauses the run for on-screen approval.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from pydantic import JsonValue

from jarvis.engine.assistant.intents import (
    HUD_PANELS,
    ConnectorEntities,
    ForgetEntities,
    Intent,
    JobListEntities,
    JobRefEntities,
    PanelEntities,
    RememberEntities,
    RoutineEntities,
    TaskEntities,
    entity_problem,
)
from jarvis.engine.assistant.persona import Persona
from jarvis.engine.assistant.timeparse import TIMEZONE, to_schedule_expression
from jarvis.engine.connectors import registry as connector_registry
from jarvis.engine.domain_events import job_update
from jarvis.engine.facade import Jarvis, NotFound
from jarvis.engine.models.jobs import Job
from jarvis.engine.schemas.job import JobCreate
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.schemas.schedule import ScheduleCreate
from jarvis.engine.policy.confirm import ConfirmationRequired

logger = logging.getLogger(__name__)

#: The real-world effect of each intent the router handles itself (as tools declare theirs).
#: Anything but "none" is refused here with the confirmation line. Connector actions aren't
#: listed: their manifest declares the effect, and the facade asks on the confirmation sheet.
EFFECTS: dict[str, str] = {
    "chat": "none",
    "hud.show_panel": "none",
    "job.list": "none",
    "job.status": "none",
    "job.cancel": "none",  # undoable: acts, then confirms in one line
    "task.run": "none",  # the agent's tools are gated one by one by the permission engine
    "routine.create": "none",
    "memory.remember": "none",
    "memory.forget": "none",  # undoable: acts, then confirms in one line
    "approval.list": "none",
    "system.status": "none",
    "connector.request": "none",  # a service no connector covers: only says so
    "unknown": "none",
}

#: Tasks longer than this run as a background job even when not asked to.
LONG_TASK_CHARS = 200
RESULT_CHARS = 200
SUMMARY_ITEMS = 3

_JOB_STATUS_WORDS = {
    "queued": ("PENDING", "QUEUED", "SCHEDULED"),
    "pending": ("PENDING", "QUEUED", "SCHEDULED"),
    "running": ("RUNNING",),
    "failed": ("FAILED",),
    "completed": ("COMPLETED",),
    "done": ("COMPLETED",),
    "finished": ("COMPLETED",),
    "cancelled": ("CANCELLED",),
    "canceled": ("CANCELLED",),
}


@dataclass
class RouteResult:
    #: One persona line ("" when the reply alone answers, as for chat).
    outcome: str = ""
    #: For hud.show_panel: the panel id the HUD should open.
    panel: str | None = None
    #: The facade method that acted, if any (for logs and tests).
    action: str | None = None
    #: Set when the action failed (the outcome line then says so).
    error: str | None = None
    data: dict[str, Any] = field(default_factory=dict)
    #: The outcome holds private data: shown and spoken locally, never stored or sent to a model.
    private: bool = False


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class Router:
    def __init__(self, jarvis: Jarvis, persona: Persona) -> None:
        self.jarvis = jarvis
        self.persona = persona

    def route(self, intent: Intent, conversation_id: str | None = None) -> RouteResult:
        line = self.persona.line
        tool = connector_registry.intent_tool(intent.intent)
        if tool is not None:
            return self._connector(tool.name, intent.entities, conversation_id)
        if EFFECTS.get(intent.intent, "irreversible") != "none":
            return RouteResult(outcome=line("confirm"))
        entities, problem = entity_problem(intent)
        if problem:
            return RouteResult(outcome=line("missing", what=problem.replace("_", " ")))
        handler = getattr(self, "_" + intent.intent.replace(".", "_"))
        try:
            return handler(entities, conversation_id)
        except ConfirmationRequired:
            return RouteResult(outcome=line("confirm"))
        except (NotFound, ValueError) as exc:
            return RouteResult(outcome=line("failed", reason=_clip(str(exc), RESULT_CHARS)), error=str(exc))
        except Exception as exc:  # noqa: BLE001 - one failed action must not crash the assistant
            logger.exception("Assistant action failed for %s", intent.intent)
            return RouteResult(outcome=line("failed", reason=_clip(str(exc) or type(exc).__name__, RESULT_CHARS)),
                               error=str(exc) or type(exc).__name__)

    def _connector(self, name: str, entities: dict[str, JsonValue], conversation_id: str | None) -> RouteResult:
        """A connector's action. One with an effect only asks: the confirmation sheet decides it."""
        fields = connector_registry.find_tool(name).action.args.model_fields
        args = {key: value for key, value in entities.items() if key in fields and value not in (None, "")}
        done = self.jarvis.run_connector_action(name, args, source="assistant", conversation_id=conversation_id)
        return RouteResult(outcome=done.text, action=name, error=done.error, private=done.private,
                           data={"status": done.status, "execution_id": done.execution_id})

    # ── handlers ────────────────────────────────────────────────────────────

    def _chat(self, _entities: None, _conversation_id: str | None) -> RouteResult:
        return RouteResult()

    def _unknown(self, _entities: None, _conversation_id: str | None) -> RouteResult:
        return RouteResult(outcome=self.persona.line("fallback"))

    def _hud_show_panel(self, entities: PanelEntities, _conversation_id: str | None) -> RouteResult:
        if entities.panel not in HUD_PANELS:
            return RouteResult(outcome=self.persona.line("panel_unknown", panel=entities.panel))
        return RouteResult(outcome=self.persona.line("panel_shown", panel=entities.panel.title()),
                           panel=entities.panel)

    def _job_list(self, entities: JobListEntities, _conversation_id: str | None) -> RouteResult:
        jobs = self.jarvis.list_jobs()
        if entities.status:
            wanted = _JOB_STATUS_WORDS.get(entities.status.lower(), (entities.status.upper(),))
            jobs = [job for job in jobs if job.status in wanted]
        if not jobs:
            return RouteResult(outcome=self.persona.line("jobs_none"), action="list_jobs")
        views = [job_update(job) for job in jobs[:SUMMARY_ITEMS]]
        summary = "; ".join(f"{view.title} ({view.state.value})" for view in views)
        return RouteResult(outcome=self.persona.line("jobs_listed", count=len(jobs), summary=summary),
                           action="list_jobs", data={"job_ids": [job.id for job in jobs]})

    def _find_job(self, ref: str | None) -> Job | None:
        if ref:
            try:
                return self.jarvis.get_job(ref)
            except NotFound:
                pass
        jobs = self.jarvis.list_jobs()  # newest first
        if not ref:
            return jobs[0] if jobs else None
        words = ref.lower().split()
        for job in jobs:
            title = job_update(job).title.lower()
            if all(word in title for word in words):
                return job
        return None

    def _job_status(self, entities: JobRefEntities, _conversation_id: str | None) -> RouteResult:
        job = self._find_job(entities.job)
        if job is None:
            return RouteResult(outcome=self.persona.line("job_not_found"), action="get_job")
        view = job_update(job)
        return RouteResult(outcome=self.persona.line("job_status", title=view.title, state=view.state.value),
                           action="get_job", data={"job_id": job.id})

    def _job_cancel(self, entities: JobRefEntities, _conversation_id: str | None) -> RouteResult:
        job = self._find_job(entities.job)
        if job is None:
            return RouteResult(outcome=self.persona.line("job_not_found"))
        cancelled = self.jarvis.cancel_job(job.id)
        return RouteResult(outcome=self.persona.line("job_cancelled", title=job_update(cancelled).title),
                           action="cancel_job", data={"job_id": job.id})

    def _task_run(self, entities: TaskEntities, _conversation_id: str | None) -> RouteResult:
        if entities.background or len(entities.task) > LONG_TASK_CHARS:
            job = self.jarvis.submit_job(JobCreate(task=entities.task))
            return RouteResult(outcome=self.persona.line("task_queued"), action="submit_job", data={"job_id": job.id})
        execution = self.jarvis.run_task(entities.task)
        data = {"execution_id": execution.id, "status": execution.status}
        if execution.status == "COMPLETED":
            result = (execution.output_data or {}).get("response") or ""
            return RouteResult(outcome=self.persona.line("task_done", result=_clip(result, RESULT_CHARS)),
                               action="run_task", data=data)
        if execution.status == "WAITING_FOR_APPROVAL":
            return RouteResult(outcome=self.persona.line("task_waiting"), action="run_task", data=data)
        reason = execution.error_message or execution.status
        return RouteResult(outcome=self.persona.line("failed", reason=_clip(reason, RESULT_CHARS)),
                           action="run_task", error=reason, data=data)

    def _routine_create(self, entities: RoutineEntities, _conversation_id: str | None) -> RouteResult:
        expression = to_schedule_expression(entities.when)
        if expression is None:
            return RouteResult(outcome=self.persona.line("routine_unparsed"))
        agents = self.jarvis.list_agents()
        if not agents:
            raise ValueError("No agent found in system. Create one first.")
        name = entities.name or _clip(entities.task, 60)
        schedule = self.jarvis.create_schedule(ScheduleCreate(
            name=name,
            agent_id=agents[0].id,
            schedule_expression=expression,
            timezone=TIMEZONE,
            task_input={"task": entities.task, "when": entities.when},
        ))
        return RouteResult(outcome=self.persona.line("routine_created", name=name, when=entities.when),
                           action="create_schedule",
                           data={"schedule_id": schedule.id, "expression": expression})

    def _memory_remember(self, entities: RememberEntities, conversation_id: str | None) -> RouteResult:
        saved = self.jarvis.propose_memory(MemoryCandidateCreate(
            scope="global",
            category="assistant",
            key=entities.key,
            content=entities.content,
            provenance={"source": "assistant", "conversation_id": conversation_id},
        ))
        return RouteResult(outcome=self.persona.line("remembered"), action="propose_memory",
                           data={"memory_id": saved["id"], "key": saved["key"]})

    def _memory_forget(self, entities: ForgetEntities, _conversation_id: str | None) -> RouteResult:
        if not self.jarvis.forget_memory(entities.key, scope="global"):
            return RouteResult(outcome=self.persona.line("memory_not_found", key=entities.key), action="forget_memory")
        return RouteResult(outcome=self.persona.line("forgotten"), action="forget_memory", data={"key": entities.key})

    def _approval_list(self, _entities: None, _conversation_id: str | None) -> RouteResult:
        approvals = self.jarvis.pending_approvals()
        if not approvals:
            return RouteResult(outcome=self.persona.line("approvals_none"), action="pending_approvals")
        summary = "; ".join(a.tool_name or a.node_key or a.request_type for a in approvals[:SUMMARY_ITEMS])
        return RouteResult(outcome=self.persona.line("approvals_listed", count=len(approvals), summary=summary),
                           action="pending_approvals", data={"approval_ids": [a.id for a in approvals]})

    def _system_status(self, _entities: None, _conversation_id: str | None) -> RouteResult:
        status = self.jarvis.status()
        return RouteResult(outcome=self.persona.line(
            "status",
            agents=status["agents"],
            jobs=status["total_jobs"],
            pending=status["pending_jobs"],
            approvals=status["pending_approvals"],
            routines=status["active_schedules"],
        ), action="status")

    def _connector_request(self, entities: ConnectorEntities, _conversation_id: str | None) -> RouteResult:
        return RouteResult(outcome=self.persona.line("connector_not_set_up", connector=entities.connector))
