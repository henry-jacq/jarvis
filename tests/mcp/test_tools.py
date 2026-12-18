"""MCP tools run end to end through the Jarvis facade on a temporary SQLite database."""

import json
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from jarvis.engine import facade
from jarvis.engine.bootstrap import prepare_database
from jarvis.engine.models.security import AuditEvent
from jarvis.engine.schemas.setting import AppSettingCreate
from jarvis.kernel.db import make_engine
from jarvis.mcp.server import handle_tool_call


@pytest.fixture()
def session_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    engine = make_engine("sqlite:///" + (tmp_path / "mcp.db").as_posix())
    prepare_database(engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    monkeypatch.setattr(facade, "SessionLocal", factory)
    yield factory
    engine.dispose()


def call(tool: str, /, **arguments):
    result = handle_tool_call(tool, arguments)
    try:
        return json.loads(result)
    except json.JSONDecodeError:
        return result


def make_agent() -> dict:
    return call("jarvis_create_agent", name="Scout", role="researcher", system_prompt="Be brief.", model_provider="mock")


def test_system_status_shape(session_factory) -> None:
    make_agent()
    status = call("jarvis_get_system_status")
    assert list(status) == [
        "status", "agents", "workflows", "projects", "active_schedules", "total_jobs",
        "pending_jobs", "pending_hitl_approvals", "queue_status", "workers",
    ]
    assert status["status"] == "ONLINE"
    assert status["agents"] == 1
    assert set(status["workers"]) == {"active", "pids", "worker_ids", "crashed"}


def test_agents_create_list_get_and_publish(session_factory) -> None:
    created = make_agent()
    assert created["name"] == "Scout" and created["active_version_id"]

    listed = call("jarvis_list_agents")
    assert [a["id"] for a in listed] == [created["id"]]

    agent = call("jarvis_get_agent", agent_id=created["id"])
    assert agent["active_version"]["model_provider"] == "mock"
    assert agent["active_version"]["system_prompt"] == "Be brief."

    version = call("jarvis_publish_agent_version", agent_id=created["id"], system_prompt="Be briefer.")
    assert version["version"] == 2 and version["model"].startswith("mock/")


def test_missing_records_report_not_found(session_factory) -> None:
    assert call("jarvis_get_agent", agent_id="nope") == "Error: Agent 'nope' not found."
    assert call("jarvis_get_job", job_id="nope") == "Error: Job 'nope' not found."
    assert call("jarvis_get_execution", execution_id="nope") == "Error: Execution 'nope' not found."
    assert call("jarvis_publish_agent_version", agent_id="nope", system_prompt="x") == "Error: Agent 'nope' not found."


def test_projects_create_and_add_task(session_factory) -> None:
    project = call("jarvis_create_project", name="Atlas", objective="Map things")
    result = call("jarvis_add_project_task", project_id=project["id"], title="Survey")
    assert result["task_count"] == 1
    assert result["added_task"] == {"title": "Survey", "description": "", "status": "pending", "priority": "medium"}

    details = call("jarvis_get_project", project_id=project["id"])
    assert details["name"] == "Atlas" and details["conversation_count"] == 0
    assert call("jarvis_list_projects")[0]["task_count"] == 1


def test_memory_propose_query_and_full(session_factory) -> None:
    call("jarvis_propose_memory", scope="global", category="conventions", key="db_engine", content="Uses SQLite")
    full = call("jarvis_get_full_memory", scope="global")
    assert full["scope"] == "global" and full["count"] == 1
    assert isinstance(call("jarvis_query_memory", query="SQLite"), list)

    decay = call("jarvis_apply_memory_decay", decay_factor=0.5)
    assert list(decay) == ["decay_factor", "records_updated", "records_evicted"]


def test_settings_mask_secrets(session_factory) -> None:
    saved = call("jarvis_set_setting", key="theme", value="dark", category="ui")
    assert saved["key"] == "theme" and saved["value"] == "dark"
    with facade.Jarvis.open() as jarvis:
        jarvis.set_setting(AppSettingCreate(key="token", value="hunter2", is_secret=True))

    listed = {s["key"]: s["value"] for s in call("jarvis_list_settings")}
    assert listed == {"theme": "dark", "token": "***"}
    assert [s["key"] for s in call("jarvis_list_settings", category="ui")] == ["theme"]


def test_background_job_submission(session_factory, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("jarvis.engine.jobs.worker_manager.WorkerManager.ensure_worker_running", lambda self: None)
    agent = make_agent()
    job = call("jarvis_submit_background_job", task="Index the repo", agent_id=agent["id"])
    assert job["worker_spawned"] is False and job["worker_pid"] is None
    assert job["status"] in ("PENDING", "QUEUED")

    listed = call("jarvis_list_jobs")
    assert [j["id"] for j in listed] == [job["job_id"]]
    details = call("jarvis_get_job", job_id=job["job_id"])
    assert details["metadata"]["task"] == "Index the repo" and details["attempt_history"] == []

    assert call("jarvis_cancel_job", job_id=job["job_id"])["status"] == "CANCELLED"


def test_audit_log_query(session_factory) -> None:
    with session_factory() as db:
        db.add_all([
            AuditEvent(action="tool_executed", tool_name="git_diff", decision="ALLOW"),
            AuditEvent(action="tool_denied", tool_name="shell", decision="DENY"),
        ])
        db.commit()
    assert len(call("jarvis_query_audit_logs")) == 2
    denied = call("jarvis_query_audit_logs", decision="DENY")
    assert [e["tool_name"] for e in denied] == ["shell"]
    assert list(denied[0]) == ["id", "actor", "action", "tool_name", "agent_id", "decision", "timestamp"]


def test_lists_on_an_empty_database(session_factory) -> None:
    for tool in (
        "jarvis_list_workers", "jarvis_list_workflows", "jarvis_list_executions", "jarvis_list_pending_approvals",
        "jarvis_list_conversations", "jarvis_list_schedules",
    ):
        assert call(tool) == [], tool
    assert call("jarvis_evaluate_schedules") == {"triggered_count": 0, "triggered": []}
