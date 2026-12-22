"""Domain events: the engine's live view, published after each database commit.

The engine already records what it does in rows (executions, execution_events,
approval requests, jobs, schedules, memory). Session hooks turn those row changes
into typed events from `jarvis.kernel.events`, so every write path publishes them
without the executors knowing:

- built in ``after_flush``, while attribute history still shows what changed;
- published in ``after_commit``, so a rolled-back transaction publishes nothing;
- sent with the bus's thread-safe emit, because the engine runs in worker threads.

Until a loop is attached to `bus` (the service does this at start-up), events are
dropped. That keeps one-shot processes such as `jarvis db seed` quiet.
"""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from jarvis.engine.models.executions import Execution, ExecutionApprovalRequest, ExecutionEvent
from jarvis.engine.models.jobs import Job, Schedule
from jarvis.engine.models.memory import AgentMemory, GlobalMemory, ProjectMemory
from jarvis.engine.models.usage import LlmUsage
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import (
    ApprovalRequested,
    ApprovalResolved,
    Event,
    ExecutionUpdated,
    JobState,
    JobUpdate,
    MemoryChanged,
    ScheduleFired,
    UsageRecorded,
    summarize_args,
)

#: The engine's bus. The service attaches its event loop; clients subscribe through the facade.
bus = EventBus()

_PENDING = "jarvis.domain_events"
_MEMORY_SCOPES = {GlobalMemory: "global", AgentMemory: "agent", ProjectMemory: "project"}
_JOB_STATES = {
    "PENDING": JobState.QUEUED,
    "QUEUED": JobState.QUEUED,
    "SCHEDULED": JobState.SCHEDULED,
    "RUNNING": JobState.RUNNING,
    "COMPLETED": JobState.SUCCEEDED,
    "FAILED": JobState.FAILED,
    "CANCELLED": JobState.CANCELLED,
}
_TITLE_LENGTH = 80


def _changed(obj: object, *names: str) -> bool:
    attrs = inspect(obj).attrs
    return any(attrs[name].history.has_changes() for name in names)


def job_update(job: Job) -> JobUpdate:
    """The HUD's view of an engine job."""
    task = str((job.metadata_info or {}).get("task") or job.job_type or "Job")
    title = task if len(task) <= _TITLE_LENGTH else task[: _TITLE_LENGTH - 1] + "…"
    state = _JOB_STATES.get(job.status, JobState.QUEUED)
    finished = state in (JobState.SUCCEEDED, JobState.FAILED, JobState.CANCELLED)
    return JobUpdate(
        job_id=job.id,
        title=title,
        state=state,
        progress=1.0 if state is JobState.SUCCEEDED else 0.0,
        detail=(job.error or "") if finished else "",
    )


def _events_for(obj: object, created: bool) -> Iterable[Event]:
    if isinstance(obj, ExecutionEvent) and created:
        yield ExecutionUpdated(execution_id=obj.execution_id, step=obj.event_type)
    elif isinstance(obj, Execution) and (created or _changed(obj, "status")):
        yield ExecutionUpdated(execution_id=obj.id, status=obj.status)
    elif isinstance(obj, ExecutionApprovalRequest):
        if created and obj.status == "PENDING":
            yield ApprovalRequested(
                approval_id=obj.id,
                execution_id=obj.execution_id,
                request_type=obj.request_type,
                tool_name=obj.tool_name,
                node_key=obj.node_key,
                on_screen_only=bool(obj.on_screen_only),
                # A connector's preview replaces the shortened summary: the sheet shows all of it.
                summary="" if obj.preview else summarize_args(obj.tool_args),
                **(obj.preview or {}),
                expires_at=obj.expires_at,
            )
        elif not created and _changed(obj, "status") and obj.status != "PENDING":
            yield ApprovalResolved(approval_id=obj.id, execution_id=obj.execution_id, decision=obj.status)
    elif isinstance(obj, Job) and (created or _changed(obj, "status", "attempts")):
        yield job_update(obj)
    elif isinstance(obj, Schedule) and not created and _changed(obj, "last_run_at"):
        yield ScheduleFired(schedule_id=obj.id, name=obj.name, next_run=obj.next_run_at)
    elif isinstance(obj, LlmUsage) and created:
        yield UsageRecorded(
            provider=obj.provider,
            model=obj.model,
            input_tokens=obj.input_tokens or 0,
            output_tokens=obj.output_tokens or 0,
            cost_inr=obj.cost_inr or 0.0,
            fallback=bool(obj.fallback),
            cap_reached=bool(obj.cap_reached),
        )


def _collect(session: Session, _flush_context: object) -> None:
    pending: list[Event] = session.info.setdefault(_PENDING, [])
    memory: dict[str, dict[str, int]] = {}
    for objects, change in ((session.new, "added"), (session.dirty, "updated"), (session.deleted, "removed")):
        for obj in objects:
            scope = _MEMORY_SCOPES.get(type(obj))
            if scope:
                if change != "updated" or session.is_modified(obj):
                    counts = memory.setdefault(scope, {"added": 0, "updated": 0, "removed": 0})
                    counts[change] += 1
            elif change != "removed":
                pending.extend(_events_for(obj, created=change == "added"))
    pending.extend(MemoryChanged(scope=scope, **counts) for scope, counts in memory.items())


def _coalesce(events: list[Event]) -> list[Event]:
    """Keep every step, but only the latest status of each job and execution in one commit."""
    latest: dict[tuple[str, str], int] = {}
    for index, item in enumerate(events):
        if isinstance(item, JobUpdate):
            latest[("job", item.job_id)] = index
        elif isinstance(item, ExecutionUpdated) and item.status is not None:
            latest[("execution", item.execution_id)] = index
    keep = set(latest.values())
    return [
        item
        for index, item in enumerate(events)
        if index in keep
        or not (isinstance(item, JobUpdate) or (isinstance(item, ExecutionUpdated) and item.status is not None))
    ]


def _publish(session: Session) -> None:
    for item in _coalesce(session.info.pop(_PENDING, [])):
        bus.emit_threadsafe(item)


def _discard(session: Session, *_args: object) -> None:
    session.info.pop(_PENDING, None)


def install() -> None:
    """Register the session hooks (idempotent; done when the engine models are imported)."""
    if not event.contains(Session, "after_flush", _collect):
        event.listen(Session, "after_flush", _collect)
        event.listen(Session, "after_commit", _publish)
        event.listen(Session, "after_rollback", _discard)


install()
