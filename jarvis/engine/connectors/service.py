"""The one path every connector action takes, whoever asks: the assistant, an agent, the CLI, REST or MCP.

- **Effect `none`:** it runs at once and is audited.
- **Anything else:** it becomes an execution with a pending approval whose preview shows everything
  that will be sent or saved. It runs only from `decide`, after the facade has spent a ConfirmToken
  from the desktop's confirmation sheet, and at most once: the request is claimed in the database
  first and nothing here retries. Unanswered requests expire.

Private actions (mail, calendar, files, now playing) are for the owner's own screen and voice. A
caller that hands results to a model (an agent, an MCP client) is refused, and neither the audit
log, nor the execution, nor a log line ever holds their arguments or results.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from pydantic import JsonValue, ValidationError
from sqlalchemy import update
from sqlalchemy.orm import Session

from jarvis.engine.assistant.persona import get_persona
from jarvis.engine.connectors import registry, runtime
from jarvis.engine.connectors.base import (
    ActionResult,
    Args,
    Confirmation,
    ConfirmationMissing,
    Connector,
    ConnectorContext,
    ConnectorError,
    NeedsDetail,
    NeedsSignIn,
    OutcomeUnknown,
    Status,
)
from jarvis.engine.connectors.registry import ConnectorTool
from jarvis.engine.models.executions import Execution, ExecutionApprovalRequest
from jarvis.engine.models.memory import GlobalMemory
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.schemas.connector import (
    ConnectorActionInfo,
    ConnectorActionResponse,
    ConnectorActivity,
    ConnectorInfo,
    ConnectorSignIn,
)
from jarvis.kernel.bus import EventBus
from jarvis.kernel.events import ApprovalResolved, ConnectorResult, ConnectorState, ConnectorStatus, ResultItem
from jarvis.kernel.net import HostNotAllowed, RequestLog, check_link, guarded_client

logger = logging.getLogger(__name__)

REQUEST_TYPE = "CONNECTOR_ACTION"
APPROVAL_TTL = timedelta(minutes=15)

#: Callers whose results stay with the owner. Anyone else is treated as handing them to a model.
LOCAL_SOURCES = frozenset({"assistant", "desktop", "cli", "rest"})
#: Callers with no place of their own to show a result, so it is also published for the HUD.
_SHOWN_ON_HUD = frozenset({"assistant", "desktop"})

#: Failures that explain themselves (a ConnectorError says if the outcome is unknown) or prove a
#: confirmed action never happened. Anything else means it may have.
_DID_NOT_HAPPEN = (ConnectorError, HostNotAllowed, ConfirmationMissing, ValidationError,
                   httpx.ConnectError, httpx.ConnectTimeout)

_ACTION, _REQUEST = "connector_action", "connector_request"


class _Recent:
    """The rows each connector last showed per conversation, for "open the second one". Memory only."""

    def __init__(self, conversations: int = 50, ttl: float = 1800.0) -> None:
        self._rows: OrderedDict[tuple[str, str], tuple[float, tuple[ResultItem, ...]]] = OrderedDict()
        self._limit, self._ttl = conversations, ttl
        self._lock = threading.Lock()

    def put(self, conversation_id: str | None, connector_id: str, items: tuple[ResultItem, ...]) -> None:
        if not (conversation_id and items):
            return
        with self._lock:
            self._rows[(conversation_id, connector_id)] = (time.monotonic(), items)
            self._rows.move_to_end((conversation_id, connector_id))
            while len(self._rows) > self._limit:
                self._rows.popitem(last=False)

    def get(self, conversation_id: str | None, connector_id: str) -> tuple[ResultItem, ...]:
        with self._lock:
            stored, items = self._rows.get((conversation_id or "", connector_id), (0.0, ()))
            return items if items and time.monotonic() - stored < self._ttl else ()

    def forget(self, connector_id: str | None = None) -> None:
        with self._lock:
            for key in [k for k in self._rows if connector_id in (None, k[1])]:
                del self._rows[key]


RECENT = _Recent()


def _utc(value: datetime | None) -> datetime | None:
    """SQLite returns naive datetimes; they were stored as UTC."""
    return value.replace(tzinfo=UTC) if value is not None and value.tzinfo is None else value


def _first_problem(exc: ValidationError) -> str:
    """The field to ask about, in plain words. Never the value that was given."""
    first = exc.errors(include_input=False, include_url=False)[0]
    return " ".join(str(part) for part in first.get("loc", ())).replace("_", " ") or "more detail"


def _request_event(connector: type[Connector], request: RequestLog) -> AuditEvent:
    return AuditEvent(
        actor=f"connector:{connector.manifest.id}", action=_REQUEST,
        details={"summary": f"{request.method} {request.host}{request.path} → {request.status or 'no answer'}",
                 "host": request.host, "path": request.path, "status": request.status, "ms": request.ms,
                 "ok": request.ok})


class ConnectorService:
    def __init__(self, db: Session, bus: EventBus) -> None:
        self.db = db
        self.bus = bus

    # ── what exists ──────────────────────────────────────────────────────

    def infos(self) -> list[ConnectorInfo]:
        return [self.info(connector) for connector in registry.connectors()]

    def info(self, connector: type[Connector]) -> ConnectorInfo:
        manifest = connector.manifest
        status = self._status(connector)
        return ConnectorInfo(
            id=manifest.id, name=manifest.name, description=manifest.description, tier=manifest.tier,
            state=status.state.value, detail=status.detail, needs_sign_in=manifest.auth != "none",
            hosts=list(manifest.hosts), opens=list(manifest.opens),
            actions=[
                ConnectorActionInfo(name=manifest.tool_name(a), title=a.title, description=a.description,
                                    effect=a.effect.value, private=a.private,
                                    input_schema=a.args.model_json_schema())
                for a in manifest.actions
            ],
        )

    def _status(self, connector: type[Connector]) -> Status:
        try:
            return self._build(connector, None, None).status()
        except Exception as exc:  # noqa: BLE001 - one broken connector must not hide the others
            logger.warning("Connector %s has no status: %s", connector.manifest.id, type(exc).__name__)
            return Status(ConnectorState.UNAVAILABLE, "Not working right now.")

    def activity(self, connector: type[Connector], limit: int = 20) -> list[ConnectorActivity]:
        rows = (
            self.db.query(AuditEvent)
            .filter(AuditEvent.actor == f"connector:{connector.manifest.id}")
            .order_by(AuditEvent.timestamp.desc())
            .limit(limit)
        )
        return [
            ConnectorActivity(at=_utc(row.timestamp), kind="request" if row.action == _REQUEST else "action",
                              summary=(row.details or {}).get("summary", ""),
                              ok=bool((row.details or {}).get("ok", True)))
            for row in rows
        ]

    # ── sign-in ──────────────────────────────────────────────────────────

    def connect(self, connector: type[Connector]) -> ConnectorSignIn:
        """Start signing in. `ConnectorError` says why it can't; the status changes once it completes.

        The sign-in finishes on another thread, after this call's session is closed, so each of
        its requests is audited as it happens, in a session of its own.
        """
        bind = self.db.get_bind()

        def audit(request: RequestLog) -> None:
            with Session(bind) as db:
                db.add(_request_event(connector, request))
                db.commit()

        url = self._build(connector, audit, None).authenticate()
        return ConnectorSignIn(connector_id=connector.manifest.id, url=url)

    def disconnect(self, connector: type[Connector]) -> ConnectorInfo:
        requests: list[RequestLog] = []
        try:
            self._build(connector, requests.append, None).disconnect()
        finally:
            RECENT.forget(connector.manifest.id)
            self._audit_requests(connector, requests)
            self._publish_statuses(connector.manifest.auth)
        return self.info(connector)

    def _publish_statuses(self, auth: str) -> None:
        """Every connector that signs in this way: ending one sign-in can end the others."""
        for connector in registry.connectors():
            if connector.manifest.auth == auth:
                self.publish_status(connector)

    def publish_status(self, connector: type[Connector]) -> None:
        manifest, status = connector.manifest, self._status(connector)
        self.bus.emit_threadsafe(ConnectorStatus(
            connector_id=manifest.id, name=manifest.name, tier=manifest.tier, state=status.state,
            detail=status.detail, needs_sign_in=manifest.auth != "none"))

    # ── actions ──────────────────────────────────────────────────────────

    def run(self, tool: ConnectorTool, args: dict[str, JsonValue], source: str = "rest",
            conversation_id: str | None = None) -> ConnectorActionResponse:
        """Run an action, or ask for it on the confirmation sheet if it has an effect."""
        local = source in LOCAL_SOURCES
        if tool.action.private and not local and not tool.needs_confirmation:
            self._audit(tool, source, "refused: private", ok=False, decision="DENY")
            return self._failed(tool, get_persona().line("connector_private"), "private")

        requests: list[RequestLog] = []
        connector = self._build(tool.connector, requests.append, conversation_id)
        try:
            prepared = self._prepare(tool, connector, args)
            if tool.needs_confirmation:
                response = self._ask(tool, connector, prepared, source)
            else:
                response = self._finish(tool, connector.run(tool.action, prepared), conversation_id)
                self._audit(tool, source, "done")
        except Exception as exc:  # noqa: BLE001 - every failure becomes one persona line
            response = self._explain(tool, exc)
            self._audit(tool, source, f"failed: {response.error}", ok=False)
            if tool.action.private and not local:
                # "Which Priya: a@x or b@y?" is private too.
                response = self._failed(tool, get_persona().line("connector_private"), "private")
        finally:
            self._audit_requests(tool.connector, requests)
        if source in _SHOWN_ON_HUD and response.status == "done":
            self._publish(tool, response)
        return response

    def _prepare(self, tool: ConnectorTool, connector: Connector, args: dict[str, JsonValue]) -> Args:
        try:
            parsed = tool.action.args.model_validate(args)
        except ValidationError as exc:
            raise NeedsDetail(_first_problem(exc)) from None
        prepared = connector.prepare(tool.action, parsed)
        if not isinstance(prepared, tool.action.args):
            raise TypeError(f"{tool.name}: prepare() must return {tool.action.args.__name__}")
        return prepared

    def _ask(self, tool: ConnectorTool, connector: Connector, args: Args, source: str) -> ConnectorActionResponse:
        """Pause on a pending approval that carries the full preview. Nothing has happened yet."""
        preview = connector.preview(tool.action, args)
        execution = Execution(type=REQUEST_TYPE, input_data={"action": tool.name, "source": source},
                              status="WAITING_FOR_APPROVAL", started_at=datetime.now(UTC))
        self.db.add(execution)
        self.db.flush()
        approval = ExecutionApprovalRequest(
            execution_id=execution.id,
            request_type=REQUEST_TYPE,
            tool_name=tool.name,
            tool_args=args.model_dump(mode="json"),
            on_screen_only=True,
            preview={"title": preview.title, "fields": [f.model_dump() for f in preview.fields],
                     "body": preview.body},
            expires_at=datetime.now(UTC) + APPROVAL_TTL,
        )
        self.db.add(approval)
        self.db.commit()
        self._audit(tool, source, "waiting for confirmation", decision="REVIEW", execution_id=execution.id)
        return ConnectorActionResponse(
            status="waiting", connector_id=tool.manifest.id, action=tool.name, title=tool.action.title,
            text=get_persona().line("confirm"), private=tool.action.private,
            execution_id=execution.id, approval_id=approval.id)

    # ── decisions ────────────────────────────────────────────────────────

    def decide(self, approval: ExecutionApprovalRequest, decision: str, feedback: str | None = None,
               confirmed: bool = False) -> Execution:
        """Carry out or drop a paused action. `confirmed` means its ConfirmToken was just spent."""
        decision = (decision or "").upper()
        if decision not in ("APPROVED", "REJECTED"):
            raise ValueError(f"Invalid decision '{decision}'. Use APPROVED or REJECTED.")
        if approval.request_type != REQUEST_TYPE:
            raise ValueError(f"Approval '{approval.id}' is not a connector action.")
        if decision == "APPROVED" and not confirmed:
            raise PermissionError("A connector action needs its confirmation from the desktop.")
        if approval.status == "PENDING" and self._expired(approval):
            self._close(approval, "EXPIRED")
        if approval.status != "PENDING":
            raise ValueError(f"Approval '{approval.id}' was already resolved ({approval.status}).")

        tool = registry.find_tool(approval.tool_name)
        args = dict(approval.tool_args or {})
        execution = self.db.get(Execution, approval.execution_id)
        if not self._close(approval, decision, feedback):
            raise ValueError(f"Approval '{approval.id}' was already resolved ({approval.status}).")
        if decision == "REJECTED":
            if tool:
                self._audit(tool, "desktop", "rejected", decision="DENY", execution_id=execution.id)
            return execution

        # From here the request is spent: whatever happens below, it can't run a second time.
        if tool is None:
            return self._settle(execution, "FAILED", error="That connector is no longer available.")
        requests: list[RequestLog] = []
        connector = self._build(tool.connector, requests.append, None)
        try:
            exact = tool.action.args.model_validate(args)
            result = connector.run(tool.action, exact, Confirmation(approval.id, tool.name))
        except Exception as exc:  # noqa: BLE001 - every failure becomes one persona line
            if not isinstance(exc, _DID_NOT_HAPPEN):
                logger.error("%s ended unexpectedly: %s", tool.name, type(exc).__name__)
                exc = OutcomeUnknown(f"please check {tool.manifest.name} before trying again.")
            response = self._explain(tool, exc)
            self._audit(tool, "desktop", f"confirmed, then failed: {response.error}", ok=False,
                        execution_id=execution.id)
        else:
            response = self._done_whatever(tool, result)
            self._audit(tool, "desktop", "confirmed and done", execution_id=execution.id)
        finally:
            self._audit_requests(tool.connector, requests)
        response.execution_id = execution.id
        self._publish(tool, response)
        text = "" if tool.action.private else response.text
        if response.status == "done":
            return self._settle(execution, "COMPLETED", response=text)
        return self._settle(execution, "FAILED", response=text, error=response.error)

    def _done_whatever(self, tool: ConnectorTool, result: ActionResult) -> ConnectorActionResponse:
        """The action happened, so a slip in describing it must not read as a failure."""
        try:
            return self._finish(tool, result, None)
        except Exception as exc:  # noqa: BLE001
            logger.error("%s worked, but its result couldn't be shown: %s", tool.name, type(exc).__name__)
            return ConnectorActionResponse(
                status="done", connector_id=tool.manifest.id, action=tool.name, title=tool.action.title,
                text=get_persona().line("done"), private=tool.action.private)

    def expire(self) -> int:
        """Close every request past its time; returns how many."""
        waiting = (
            self.db.query(ExecutionApprovalRequest)
            .filter(ExecutionApprovalRequest.request_type == REQUEST_TYPE,
                    ExecutionApprovalRequest.status == "PENDING")
            .all()
        )
        return sum(self._close(approval, "EXPIRED") for approval in waiting if self._expired(approval))

    @staticmethod
    def _expired(approval: ExecutionApprovalRequest) -> bool:
        expires = _utc(approval.expires_at)
        return expires is None or expires <= datetime.now(UTC)

    def _close(self, approval: ExecutionApprovalRequest, status: str, feedback: str | None = None) -> bool:
        """Claim a pending request for one decision (atomically: only one caller gets True).

        A private request's arguments and preview are erased in the same step.
        """
        tool = registry.find_tool(approval.tool_name)
        values: dict[str, object] = {"status": status, "reviewer_feedback": feedback, "resolved_at": datetime.now(UTC)}
        if tool is None or tool.action.private:
            values |= {"tool_args": {}, "preview": None}
        claimed = self.db.execute(
            update(ExecutionApprovalRequest)
            .where(ExecutionApprovalRequest.id == approval.id, ExecutionApprovalRequest.status == "PENDING")
            .values(**values)
            .execution_options(synchronize_session=False)
        ).rowcount == 1
        if claimed:
            state = "RUNNING" if status == "APPROVED" else "CANCELLED"
            execution = self.db.get(Execution, approval.execution_id)
            execution.status = state
            if state == "CANCELLED":
                execution.completed_at = datetime.now(UTC)
                execution.error_message = "Not confirmed in time." if status == "EXPIRED" else "Rejected on the desktop."
        self.db.commit()
        self.db.refresh(approval)
        if claimed:  # a bulk update skips the session hooks that publish this for other approvals
            self.bus.emit_threadsafe(ApprovalResolved(
                approval_id=approval.id, execution_id=approval.execution_id, decision=status))
        return claimed

    def _settle(self, execution: Execution, status: str, response: str = "", error: str | None = None) -> Execution:
        execution.status = status
        execution.output_data = {"response": response}
        execution.error_message = error
        execution.completed_at = datetime.now(UTC)
        self.db.commit()
        self.db.refresh(execution)
        return execution

    # ── shared pieces ────────────────────────────────────────────────────

    def _build(self, connector: type[Connector], on_request: Callable[[RequestLog], None] | None,
               conversation_id: str | None) -> Connector:
        manifest = connector.manifest
        return connector(ConnectorContext(
            http=lambda: guarded_client(manifest.hosts, on_request, runtime.current.transport()),
            open_link=lambda url: runtime.current.open_link(check_link(url, manifest.opens)),
            now=lambda: runtime.current.now(),
            recent=RECENT.get(conversation_id, manifest.id),
            memories=lambda: {row.key: row.content for row in self.db.query(GlobalMemory).all()},
            status_changed=lambda: self.publish_status(connector),
            media_player=runtime.current.media_player,
            machine=runtime.current.machine,
        ))

    def _finish(self, tool: ConnectorTool, result: ActionResult, conversation_id: str | None) -> ConnectorActionResponse:
        items = tuple(result.items)
        RECENT.put(conversation_id, tool.manifest.id, items)
        return ConnectorActionResponse(
            status="done", connector_id=tool.manifest.id, action=tool.name, title=result.title or tool.action.title,
            text=get_persona().line(result.say.template, **result.say.values),
            items=list(items), link=check_link(result.link, tool.manifest.opens) if result.link else "",
            private=tool.action.private)

    def _explain(self, tool: ConnectorTool, exc: Exception) -> ConnectorActionResponse:
        """One persona line for a failure, and a short reason that holds nothing private."""
        line, name = get_persona().line, tool.manifest.name
        if isinstance(exc, NeedsSignIn):
            return self._failed(tool, line("connector_sign_in", connector=name), "sign-in needed")
        if isinstance(exc, NeedsDetail):
            return self._failed(tool, line("missing", what=str(exc)), "more detail needed")
        if isinstance(exc, OutcomeUnknown):
            return self._failed(tool, line("outcome_unknown", reason=str(exc)), "outcome unknown")
        if isinstance(exc, ConnectorError):
            return self._failed(tool, line("failed", reason=str(exc)), "the connector reported a problem")
        if isinstance(exc, HostNotAllowed):
            return self._failed(tool, line("failed", reason=str(exc)), "blocked by the manifest")
        if isinstance(exc, httpx.HTTPError):
            return self._failed(tool, line("failed", reason=f"I couldn't reach {name}."), type(exc).__name__)
        # The message or traceback of an unexpected error could quote private data.
        logger.error("%s failed: %s", tool.name, type(exc).__name__, exc_info=not tool.action.private)
        return self._failed(tool, line("failed", reason=f"{name} hit an unexpected problem."), type(exc).__name__)

    @staticmethod
    def _failed(tool: ConnectorTool, text: str, error: str) -> ConnectorActionResponse:
        return ConnectorActionResponse(status="failed", connector_id=tool.manifest.id, action=tool.name,
                                       title=tool.action.title, text=text, private=tool.action.private, error=error)

    def _publish(self, tool: ConnectorTool, response: ConnectorActionResponse) -> None:
        self.bus.emit_threadsafe(ConnectorResult(
            connector_id=tool.manifest.id, action=tool.name, title=response.title, text=response.text,
            items=response.items, link=response.link, ok=response.status == "done", private=response.private,
            execution_id=response.execution_id))

    def _audit(self, tool: ConnectorTool, source: str, what: str, *, ok: bool = True, decision: str = "ALLOW",
               execution_id: str | None = None) -> None:
        self.db.add(AuditEvent(
            actor=f"connector:{tool.manifest.id}", action=_ACTION, tool_name=tool.name, decision=decision,
            execution_id=execution_id,
            details={"summary": f"{tool.action.title}: {what}", "source": source, "ok": ok}))
        self.db.commit()

    def _audit_requests(self, connector: type[Connector], requests: list[RequestLog]) -> None:
        self.db.add_all(_request_event(connector, request) for request in requests)
        if requests:
            self.db.commit()
