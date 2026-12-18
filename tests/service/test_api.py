"""REST endpoints go through the facade; exercised against a temporary SQLite database."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from jarvis.engine.bootstrap import prepare_database
from jarvis.kernel.db import get_db, make_engine
from jarvis.service.app import app
from jarvis.service.auth import service_token


@pytest.fixture
def client(tmp_path: Path):
    engine = make_engine("sqlite:///" + (tmp_path / "api.db").as_posix())
    prepare_database(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    try:
        # No `with`: the lifespan's worker threads stay off.
        yield TestClient(app, headers={"Authorization": f"Bearer {service_token()}"})
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


AGENT = {
    "name": "API Agent",
    "role": "Tester",
    "initial_version": {"system_prompt": "Answer briefly.", "model_provider": "mock", "model_name": "mock-model"},
}


def test_agents_and_not_found(client: TestClient) -> None:
    agent = client.post("/api/v1/agents", json=AGENT).json()
    assert [a["id"] for a in client.get("/api/v1/agents").json()] == [agent["id"]]
    assert client.get(f"/api/v1/agents/{agent['id']}").json()["name"] == "API Agent"

    missing = client.get("/api/v1/agents/nope")
    assert missing.status_code == 404
    assert missing.json() == {"detail": "Agent 'nope' not found."}
    assert client.post("/api/v1/agents/nope/versions", json=AGENT["initial_version"]).status_code == 404
    assert client.get("/api/v1/settings/missing").status_code == 404
    assert client.get("/api/v1/executions/missing").status_code == 404


def test_run_a_task_and_inspect_it(client: TestClient) -> None:
    agent = client.post("/api/v1/agents", json=AGENT).json()
    execution = client.post("/api/v1/executions/submit", json={"task": "Say hi", "agent_id": agent["id"]}).json()
    assert execution["status"] == "COMPLETED"
    assert client.get(f"/api/v1/executions/{execution['id']}").json()["id"] == execution["id"]
    assert client.get(f"/api/v1/executions/{execution['id']}/events").json()
    assert client.post("/api/v1/executions/submit", json={"task": "x", "agent_id": "nope"}).status_code == 400


def test_jobs_projects_settings_memory(client: TestClient) -> None:
    agent = client.post("/api/v1/agents", json=AGENT).json()
    job = client.post("/api/v1/jobs/submit", json={"task": "Later", "agent_id": agent["id"]}).json()
    assert job["status"] == "QUEUED"
    detail = client.get(f"/api/v1/jobs/{job['id']}").json()
    assert detail["attempts_history"] == []
    assert client.post(f"/api/v1/jobs/{job['id']}/cancel").json()["status"] == "CANCELLED"

    project = client.post("/api/v1/projects", json={"name": "Site"}).json()
    updated = client.post(f"/api/v1/projects/{project['id']}/tasks", json={"title": "Ship"}).json()
    assert updated["project_tasks"][0]["title"] == "Ship"

    client.post("/api/v1/settings", json={"key": "theme", "value": "jarvis-blue", "category": "ui"})
    assert client.get("/api/v1/settings/theme").json()["value"] == "jarvis-blue"

    client.post("/api/v1/memory/candidate", json={"scope": "global", "key": "tz", "content": "IST"})
    assert client.get("/api/v1/memory/context", params={"scopes": "global"}).json()["global"]

    assert "providers" in client.get("/api/v1/llm/providers").json()
    assert client.get("/api/v1/queue/status").status_code == 200
    assert client.get("/api/v1/audit").status_code == 200
