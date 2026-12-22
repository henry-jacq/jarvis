"""A typed Python client for the Jarvis engine service.

    from jarvis.client import JarvisClient, ensure_service

    ensure_service()                       # start `jarvis serve` in the background if needed
    with JarvisClient() as client:         # finds the service and its token by itself
        agent = client.list_agents()[0]
        run = client.run_task("Summarise the repo", agent_id=agent.id)

    async for event in client.events():    # typed kernel events, reconnecting with a replay cursor
        ...

The service's address comes from `JARVIS_HOME/service.json` (written by `jarvis serve`),
falling back to the HOST and PORT settings; the token comes from the OS keyring (or
`JARVIS_SERVICE_TOKEN`). Responses are the engine's own Pydantic schemas.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, JsonValue, TypeAdapter

from jarvis.engine.schemas.agent import AgentCreate, AgentResponse, AgentVersionCreate, AgentVersionResponse
from jarvis.engine.schemas.assistant import UsageSummary, UtteranceAccepted, UtteranceRequest
from jarvis.engine.schemas.connector import (
    ConnectorActionResponse,
    ConnectorActivity,
    ConnectorInfo,
    ConnectorSignIn,
)
from jarvis.engine.schemas.conversation import ConversationCreate, ConversationResponse, MessageResponse
from jarvis.engine.schemas.execution import ApprovalRequestResponse, ExecutionEventResponse, ExecutionResponse
from jarvis.engine.schemas.job import JobAttemptResponse, JobCreate, JobResponse
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.engine.schemas.project import ProjectCreate, ProjectResponse
from jarvis.engine.schemas.schedule import ScheduleCreate, ScheduleResponse
from jarvis.engine.schemas.setting import AppSettingCreate, AppSettingResponse
from jarvis.engine.schemas.workflow import WorkflowCreate, WorkflowGraphResponse, WorkflowResponse
from jarvis.engine.schemas.worker import WorkerProcessResponse
from jarvis.kernel.config import jarvis_home, settings
from jarvis.kernel.events import Event, event_from_json

__all__ = [
    "ApiError",
    "JarvisClient",
    "ServiceUnavailable",
    "Unauthorized",
    "default_base_url",
    "ensure_service",
]

M = TypeVar("M", bound=BaseModel)

API = "/api/v1"
_WILDCARD_HOSTS = {"", "0.0.0.0", "::", "[::]"}


class ApiError(RuntimeError):
    """The service answered with an error status."""

    def __init__(self, status_code: int, detail: Any) -> None:
        super().__init__(f"{status_code}: {detail}")
        self.status_code = status_code
        self.detail = detail


class Unauthorized(ApiError):
    """The token is missing or wrong (or the WebSocket was refused for it)."""


class ServiceUnavailable(RuntimeError):
    """The service is not running and could not be started."""


def default_base_url() -> str:
    """Where the service listens: service.json if it is running, else the HOST/PORT settings."""
    from jarvis.service.lock import read_service_info

    info = read_service_info() or {}
    host = str(info.get("host") or settings.HOST)
    port = int(info.get("port") or settings.PORT)
    if host in _WILDCARD_HOSTS:
        host = "127.0.0.1"
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"http://{host}:{port}"


def _default_token() -> str | None:
    from jarvis.service.auth import service_token

    return service_token(create=False)


class JarvisClient:
    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        *,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or default_base_url()).rstrip("/")
        self.token = token if token is not None else _default_token()
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        self._http = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout, transport=transport)

    # ── plumbing ────────────────────────────────────────────────────────────

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> JarvisClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise ServiceUnavailable(f"Jarvis service not reachable at {self.base_url}: {exc}") from exc
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail", response.text)
            except ValueError:
                detail = response.text
            error = Unauthorized if response.status_code == 401 else ApiError
            raise error(response.status_code, detail)
        return response.json()

    def _get(self, path: str, **params: Any) -> Any:
        return self._call("GET", API + path, params={k: v for k, v in params.items() if v is not None})

    def _post(self, path: str, body: BaseModel | dict[str, Any] | None = None) -> Any:
        if isinstance(body, BaseModel):
            body = body.model_dump(mode="json", exclude_unset=True)
        return self._call("POST", API + path, json=body)

    @staticmethod
    def _one(model: type[M], data: Any) -> M:
        return model.model_validate(data)

    @staticmethod
    def _many(model: type[M], data: Any) -> list[M]:
        return TypeAdapter(list[model]).validate_python(data)  # type: ignore[valid-type]

    # ── system ──────────────────────────────────────────────────────────────

    def health(self) -> dict[str, Any]:
        """{"status": "ok", "version", "pid"}; needs no token."""
        return self._call("GET", "/health")

    def status(self) -> dict[str, Any]:
        return self._get("/status")

    def llm_providers(self) -> dict[str, Any]:
        return self._get("/llm/providers")

    def list_workers(self) -> list[WorkerProcessResponse]:
        return self._many(WorkerProcessResponse, self._get("/workers"))

    # ── agents and executions ───────────────────────────────────────────────

    def list_agents(self) -> list[AgentResponse]:
        return self._many(AgentResponse, self._get("/agents"))

    def get_agent(self, agent_id: str) -> AgentResponse:
        return self._one(AgentResponse, self._get(f"/agents/{agent_id}"))

    def active_agent_version(self, agent_id: str) -> AgentVersionResponse | None:
        data = self._get(f"/agents/{agent_id}/active-version")
        return None if data is None else self._one(AgentVersionResponse, data)

    def create_agent(self, payload: AgentCreate) -> AgentResponse:
        return self._one(AgentResponse, self._post("/agents", payload))

    def publish_agent_version(self, agent_id: str, payload: AgentVersionCreate) -> AgentVersionResponse:
        return self._one(AgentVersionResponse, self._post(f"/agents/{agent_id}/versions", payload))

    def run_task(
        self,
        task: str,
        agent_id: str,
        project_id: str | None = None,
        override_config: dict[str, Any] | None = None,
    ) -> ExecutionResponse:
        body = {"task": task, "agent_id": agent_id, "project_id": project_id, "override_config": override_config}
        return self._one(ExecutionResponse, self._post("/executions/submit", body))

    def list_executions(
        self, status: str | None = None, type: str | None = None, limit: int | None = None
    ) -> list[ExecutionResponse]:
        return self._many(ExecutionResponse, self._get("/executions", status=status, type=type, limit=limit))

    def get_execution(self, execution_id: str) -> ExecutionResponse:
        return self._one(ExecutionResponse, self._get(f"/executions/{execution_id}"))

    def execution_events(self, execution_id: str) -> list[ExecutionEventResponse]:
        return self._many(ExecutionEventResponse, self._get(f"/executions/{execution_id}/events"))

    # ── workflows and approvals ─────────────────────────────────────────────

    def list_workflows(self) -> list[WorkflowResponse]:
        return self._many(WorkflowResponse, self._get("/workflows"))

    def get_workflow(self, workflow_id: str) -> WorkflowResponse:
        return self._one(WorkflowResponse, self._get(f"/workflows/{workflow_id}"))

    def workflow_graph(self, workflow_id: str) -> WorkflowGraphResponse:
        """The workflow with its active version's nodes, edges and agent bindings."""
        return self._one(WorkflowGraphResponse, self._get(f"/workflows/{workflow_id}/graph"))

    def create_workflow(self, payload: WorkflowCreate) -> WorkflowResponse:
        return self._one(WorkflowResponse, self._post("/workflows", payload))

    def run_workflow(
        self,
        workflow_id: str,
        task: str,
        project_id: str | None = None,
        override_config: dict[str, Any] | None = None,
    ) -> ExecutionResponse:
        body = {"workflow_id": workflow_id, "task": task, "project_id": project_id, "override_config": override_config}
        return self._one(ExecutionResponse, self._post("/workflows/submit", body))

    def pending_approvals(self) -> list[ApprovalRequestResponse]:
        return self._many(ApprovalRequestResponse, self._get("/executions/approvals/pending"))

    def decide_approval(
        self, execution_id: str, approval_id: str, decision: str, feedback: str | None = None
    ) -> ExecutionResponse:
        body = {"decision": decision, "feedback": feedback}
        path = f"/executions/{execution_id}/approvals/{approval_id}/decision"
        return self._one(ExecutionResponse, self._post(path, body))

    # ── connectors ──────────────────────────────────────────────────────────

    def connectors(self) -> list[ConnectorInfo]:
        return self._many(ConnectorInfo, self._get("/connectors"))

    def connect(self, connector_id: str) -> ConnectorSignIn:
        """Start signing in: open the returned page; a ConnectorStatus event follows."""
        return self._one(ConnectorSignIn, self._post(f"/connectors/{connector_id}/connect"))

    def disconnect(self, connector_id: str) -> ConnectorInfo:
        return self._one(ConnectorInfo, self._post(f"/connectors/{connector_id}/disconnect"))

    def connector_activity(self, connector_id: str, limit: int = 20) -> list[ConnectorActivity]:
        return self._many(ConnectorActivity, self._get(f"/connectors/{connector_id}/activity", limit=limit))

    def run_connector(self, name: str, args: dict[str, JsonValue] | None = None, source: str = "rest",
                      conversation_id: str | None = None) -> ConnectorActionResponse:
        """Run one action. Status "waiting" means the desktop's confirmation sheet has it now."""
        body = {"args": args or {}, "source": source, "conversation_id": conversation_id}
        return self._one(ConnectorActionResponse, self._post(f"/connectors/actions/{name}", body))

    # ── projects, jobs, schedules ───────────────────────────────────────────

    def list_projects(self) -> list[ProjectResponse]:
        return self._many(ProjectResponse, self._get("/projects"))

    def get_project(self, project_id: str) -> ProjectResponse:
        return self._one(ProjectResponse, self._get(f"/projects/{project_id}"))

    def create_project(self, payload: ProjectCreate) -> ProjectResponse:
        return self._one(ProjectResponse, self._post("/projects", payload))

    def add_project_task(self, project_id: str, task: dict[str, Any]) -> ProjectResponse:
        return self._one(ProjectResponse, self._post(f"/projects/{project_id}/tasks", task))

    def project_conversations(self, project_id: str) -> list[ConversationResponse]:
        return self._many(ConversationResponse, self._get(f"/projects/{project_id}/conversations"))

    # ── conversations ───────────────────────────────────────────────────────

    def list_conversations(self, project_id: str | None = None, limit: int | None = None) -> list[ConversationResponse]:
        return self._many(ConversationResponse, self._get("/conversations", project_id=project_id, limit=limit))

    def create_conversation(self, payload: ConversationCreate) -> ConversationResponse:
        return self._one(ConversationResponse, self._post("/conversations", payload))

    def conversation_messages(self, conversation_id: str, limit: int = 50) -> list[MessageResponse]:
        return self._many(MessageResponse, self._get(f"/conversations/{conversation_id}/messages", limit=limit))

    def submit_job(self, payload: JobCreate) -> JobResponse:
        return self._one(JobResponse, self._post("/jobs/submit", payload))

    def list_jobs(self, status: str | None = None, limit: int | None = None) -> list[JobResponse]:
        return self._many(JobResponse, self._get("/jobs", status=status, limit=limit))

    def get_job(self, job_id: str) -> JobResponse:
        return self._one(JobResponse, self._get(f"/jobs/{job_id}"))

    def job_attempts(self, job_id: str) -> list[JobAttemptResponse]:
        return self._many(JobAttemptResponse, self._get(f"/jobs/{job_id}/attempts"))

    def cancel_job(self, job_id: str) -> JobResponse:
        return self._one(JobResponse, self._post(f"/jobs/{job_id}/cancel"))

    def list_schedules(self) -> list[ScheduleResponse]:
        return self._many(ScheduleResponse, self._get("/schedules"))

    def get_schedule(self, schedule_id: str) -> ScheduleResponse:
        return self._one(ScheduleResponse, self._get(f"/schedules/{schedule_id}"))

    def create_schedule(self, payload: ScheduleCreate) -> ScheduleResponse:
        return self._one(ScheduleResponse, self._post("/schedules", payload))

    def evaluate_schedules(self) -> list[dict[str, Any]]:
        return self._post("/schedules/evaluate")["triggered_jobs"]

    # ── memory, settings, audit ─────────────────────────────────────────────

    def memory_context(
        self,
        scopes: list[str] | tuple[str, ...] = ("global", "agent", "project"),
        agent_id: str | None = None,
        project_id: str | None = None,
        min_importance: float = 0.0,
    ) -> dict[str, list[dict[str, Any]]]:
        return self._get(
            "/memory/context",
            scopes=",".join(scopes),
            agent_id=agent_id,
            project_id=project_id,
            min_importance=min_importance or None,
        )

    def search_memory(
        self, query: str, scopes: list[str] | tuple[str, ...] = ("global", "agent", "project")
    ) -> list[dict[str, Any]]:
        return self._get("/memory/search", query=query, scopes=",".join(scopes))

    def decay_memory(self, decay_factor: float = 0.9) -> tuple[int, int]:
        """Lower every memory's importance; returns (records updated, records evicted)."""
        result = self._post("/memory/decay", {"decay_factor": decay_factor})
        return result["records_updated"], result["records_evicted"]

    def propose_memory(self, candidate: MemoryCandidateCreate) -> dict[str, Any]:
        return self._post("/memory/candidate", candidate)

    def list_settings(self, category: str | None = None) -> list[AppSettingResponse]:
        return self._many(AppSettingResponse, self._get("/settings", category=category))

    def get_setting(self, key: str) -> AppSettingResponse:
        return self._one(AppSettingResponse, self._get(f"/settings/{key}"))

    def set_setting(self, payload: AppSettingCreate) -> AppSettingResponse:
        return self._one(AppSettingResponse, self._post("/settings", payload))

    def audit_events(
        self,
        action: str | None = None,
        decision: str | None = None,
        execution_id: str | None = None,
        project_id: str | None = None,
        limit: int = 50,
        agent_id: str | None = None,
        tool_name: str | None = None,
    ) -> list[dict[str, Any]]:
        return self._get(
            "/audit",
            action=action,
            decision=decision,
            execution_id=execution_id,
            project_id=project_id,
            agent_id=agent_id,
            tool_name=tool_name,
            limit=limit,
        )

    # ── assistant ───────────────────────────────────────────────────────────

    def ask(self, text: str, conversation_id: str | None = None, source: str = "typed") -> UtteranceAccepted:
        """Give the assistant an utterance. The reply streams as AssistantReply events with the
        returned reply_id (see `events()`); the call itself returns at once."""
        payload = UtteranceRequest(text=text, conversation_id=conversation_id, source=source)
        return self._one(UtteranceAccepted, self._post("/assistant/utterances", payload))

    def usage_summary(self) -> UsageSummary:
        """LLM spend today and this month (IST), per provider, with the monthly cap."""
        return self._one(UsageSummary, self._get("/assistant/usage"))

    # ── live events ─────────────────────────────────────────────────────────

    def events_url(self, after: str | None = None) -> str:
        url = "ws" + self.base_url.removeprefix("http") + API + "/events"
        return f"{url}?after={after}" if after else url

    async def events(
        self,
        after: str | None = None,
        *,
        reconnect: bool = True,
        on_open: Callable[[], Awaitable[None]] | None = None,
        retry_delay: float = 1.0,
        max_retry_delay: float = 30.0,
    ) -> AsyncIterator[Event]:
        """Yield typed kernel events as the service publishes them.

        Starts with the service's replay history after `after` (all of it if None). When the
        connection drops, it reconnects from the last event received, so nothing is missed
        while the service keeps it in history. A refused token raises `Unauthorized`.

        `on_open` runs each time a connection is up, before its first event. The service is
        already listening for this client by then, so current state fetched there has no gap
        between it and the events that follow.
        """
        from websockets.asyncio.client import connect
        from websockets.exceptions import ConnectionClosed, InvalidStatus

        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        cursor, delay = after, retry_delay
        while True:
            try:
                async with connect(self.events_url(cursor), additional_headers=headers) as socket:
                    delay = retry_delay
                    if on_open is not None:
                        await on_open()
                    async for raw in socket:
                        event = event_from_json(json.loads(raw))
                        if event.replayable:  # the service can't resume after an event it didn't keep
                            cursor = event.id
                        yield event
                    if socket.close_code == 1008:
                        raise Unauthorized(401, "The service refused the token.")
            except InvalidStatus as exc:  # refused during the handshake
                status = exc.response.status_code
                if status in (401, 403):
                    raise Unauthorized(401, "The service refused the token.") from exc
                if not reconnect:
                    raise ServiceUnavailable(f"Event stream refused with HTTP {status}") from exc
            except (OSError, ConnectionClosed) as exc:
                if isinstance(exc, ConnectionClosed) and exc.rcvd and exc.rcvd.code == 1008:
                    raise Unauthorized(401, "The service refused the token.") from exc
                if not reconnect:
                    raise ServiceUnavailable(f"Event stream lost: {exc}") from exc
            if not reconnect:
                return
            await asyncio.sleep(delay)
            delay = min(delay * 2, max_retry_delay)


# ── starting the service ────────────────────────────────────────────────────


def _healthy(base_url: str) -> bool:
    try:
        return httpx.get(base_url + "/health", timeout=1.0).status_code == 200
    except httpx.HTTPError:
        return False


def _spawn_service() -> subprocess.Popen[bytes]:
    """Start `jarvis serve` detached: no console window, output to JARVIS_HOME/logs/service.log."""
    logs = jarvis_home() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = open(logs / "service.log", "ab")  # noqa: SIM115  (handed to the child)
    kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT, "close_fds": True}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen([sys.executable, "-m", "jarvis", "serve"], env=os.environ.copy(), **kwargs)
    finally:
        log.close()


def ensure_service(timeout: float = 30.0, base_url: str | None = None) -> str:
    """Make sure the service answers /health, starting it in the background if needed.

    Returns the base URL. Raises `ServiceUnavailable` if it isn't healthy within `timeout`.
    """
    url = (base_url or default_base_url()).rstrip("/")
    if _healthy(url):
        return url
    process = _spawn_service()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if base_url is None:
            url = default_base_url().rstrip("/")  # the new service records its address in service.json
        if _healthy(url):
            return url
        if process.poll() is not None and not _healthy(url):
            raise ServiceUnavailable(
                f"`jarvis serve` exited with code {process.returncode}; see {jarvis_home() / 'logs' / 'service.log'}"
            )
        time.sleep(0.25)
    raise ServiceUnavailable(f"Jarvis service did not become healthy at {url} within {timeout:.0f}s")


# ── desktop confirmations (step 5b) ─────────────────────────────────────────
# Kept in one block, apart from the general client above. Only the desktop app
# uses this: it holds the pairing key, so it alone can mint ConfirmTokens.


class DesktopClient(JarvisClient):
    """The desktop's client: approvals that need on-screen confirmation."""

    def mint_confirm_token(self, approval_id: str) -> str:
        """Ask the service for a single-use ConfirmToken for `approval_id` (needs the pairing key)."""
        from jarvis.engine.policy.confirm import pairing_proof

        response = self._call(
            "POST",
            f"{API}/approvals/{approval_id}/confirm-token",
            headers={"X-Jarvis-Pairing": pairing_proof(approval_id)},
        )
        return str(response["confirm_token"])

    def decide_confirmed(
        self,
        execution_id: str,
        approval_id: str,
        decision: str,
        confirm_token: str | None = None,
        feedback: str | None = None,
    ) -> ExecutionResponse:
        """Like `decide_approval`, sending the ConfirmToken an on-screen-only approval needs."""
        headers = {"X-Jarvis-Confirm": confirm_token} if confirm_token else {}
        path = f"{API}/executions/{execution_id}/approvals/{approval_id}/decision"
        body = {"decision": decision, "feedback": feedback}
        return self._one(ExecutionResponse, self._call("POST", path, json=body, headers=headers))


__all__ += ["DesktopClient"]
