"""On-screen-only approvals: only the paired desktop can approve them, with a ConfirmToken."""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from jarvis.engine import llm
from jarvis.engine.agents.agent_service import AgentService
from jarvis.engine.agents.executor import SimpleAgentExecutor
from jarvis.engine.llm import LLMProvider, LLMResponse, ProviderConfig, register_provider, register_provider_type
from jarvis.engine.models.executions import ExecutionApprovalRequest
from jarvis.engine.policy import confirm
from jarvis.engine.policy.confirm import CONFIRM_TOKENS, ConfirmTokens, pairing_proof
from jarvis.engine.policy.effects import ToolEffect, parse_effect, tool_effect
from jarvis.engine.policy.permission_engine import PermissionEngine
from jarvis.engine.schemas.agent import AgentCreate, AgentVersionCreate
from jarvis.engine.tools import builtin
from jarvis.kernel.db import get_db
from jarvis.service.app import app
from jarvis.service.auth import service_token
from tests.support import fresh_database

SCRIPT: list[str] = []


@register_provider_type("confirm-scripted")
class _Scripted(LLMProvider):
    def generate(self, request):
        text = SCRIPT.pop(0) if SCRIPT else "Done."
        return LLMResponse(text=text, provider="confirm-scripted", model="s", input_tokens=1, output_tokens=1)


SENT: list[str] = []


def _send_note(text: str = "") -> dict:
    SENT.append(text)
    return {"sent": True}


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setitem(builtin.BUILTIN_TOOL_MAP, "send_note", {
        "function": _send_note,
        "description": "Sends a note to someone.",
        "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}},
        "risk_level": "HIGH",
        "effect": "message",
    })
    engine = fresh_database(tmp_path / "confirm.db")
    Session = sessionmaker(bind=engine, autoflush=False)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    register_provider(ProviderConfig(name="confirm-scripted", type="confirm-scripted"))
    app.dependency_overrides[get_db] = override
    SCRIPT.clear()
    SENT.clear()
    CONFIRM_TOKENS.clear()
    confirm.pairing_key(create=True)
    db = Session()
    client = TestClient(app, headers={"Authorization": f"Bearer {service_token()}"})
    try:
        yield db, client
    finally:
        db.close()
        app.dependency_overrides.clear()
        llm.registry._RUNTIME_CONFIGS.pop("confirm-scripted", None)
        engine.dispose()


def _pending(db, tool: str, policy: dict) -> ExecutionApprovalRequest:
    agent = AgentService(db).create_agent(AgentCreate(name=f"A-{uuid.uuid4().hex[:8]}", role="R",
        initial_version=AgentVersionCreate(
            system_prompt="T.", model_provider="confirm-scripted", model_name="s", tool_policy=policy)))
    SCRIPT.append(f'TOOL: {tool}({{"text": "hi"}})' if tool == "send_note" else f"TOOL: {tool}()")
    run = SimpleAgentExecutor(db).execute(task="t", agent_id=agent.id)
    assert run.status == "WAITING_FOR_APPROVAL"
    approval = db.query(ExecutionApprovalRequest).filter_by(execution_id=run.id).one()
    db.commit()  # end the read transaction so the service's writes never wait on this session
    return approval


def _decide(client: TestClient, approval: ExecutionApprovalRequest, decision: str, token: str | None = None):
    headers = {"X-Jarvis-Confirm": token} if token else {}
    return client.post(
        f"/api/v1/executions/{approval.execution_id}/approvals/{approval.id}/decision",
        json={"decision": decision}, headers=headers,
    )


def _mint(client: TestClient, approval_id: str, proof: str | None = None):
    proof = pairing_proof(approval_id) if proof is None else proof
    return client.post(f"/api/v1/approvals/{approval_id}/confirm-token", headers={"X-Jarvis-Pairing": proof})


def test_effects_are_declared_and_unknown_labels_fail_closed(env) -> None:
    db, _ = env
    assert tool_effect(db, "list_directory") is ToolEffect.NONE
    assert tool_effect(db, "send_note") is ToolEffect.MESSAGE
    assert parse_effect("teleport") is ToolEffect.IRREVERSIBLE
    assert parse_effect(None) is ToolEffect.NONE


def test_effectful_tools_always_need_review(env) -> None:
    db, _ = env
    approval = _pending(db, "send_note", {"allowed": ["send_note"]})  # allowed, yet still reviewed
    assert approval.on_screen_only is True
    assert SENT == []


def test_rest_cannot_approve_without_a_confirm_token(env) -> None:
    db, client = env
    approval = _pending(db, "send_note", {"allowed": ["send_note"]})
    listed = client.get("/api/v1/executions/approvals/pending").json()
    assert listed[0]["on_screen_only"] is True

    refused = _decide(client, approval, "APPROVED")
    assert refused.status_code == 403
    assert "confirm it on the Jarvis desktop" in refused.json()["detail"]
    assert _decide(client, approval, "APPROVED", token="made-up").status_code == 403
    assert SENT == []


def test_the_paired_desktop_mints_a_single_use_token(env) -> None:
    db, client = env
    approval = _pending(db, "send_note", {"allowed": ["send_note"]})

    assert _mint(client, approval.id, proof="forged").status_code == 403
    minted = _mint(client, approval.id)
    assert minted.status_code == 200 and minted.json()["expires_in"] == 120
    token = minted.json()["confirm_token"]

    done = _decide(client, approval, "APPROVED", token=token)
    assert done.status_code == 200 and done.json()["status"] == "COMPLETED"
    assert SENT == ["hi"]
    assert _mint(client, approval.id).status_code == 400  # already resolved


def test_a_token_is_bound_to_its_approval_and_spent_on_use(env) -> None:
    db, client = env
    first = _pending(db, "send_note", {"allowed": ["send_note"]})
    second = _pending(db, "send_note", {"allowed": ["send_note"]})
    token = _mint(client, first.id).json()["confirm_token"]
    assert _decide(client, second, "APPROVED", token=token).status_code == 403  # wrong approval
    assert _decide(client, first, "APPROVED", token=token).status_code == 403  # spent by that attempt


def test_tokens_expire() -> None:
    now = [100.0]
    tokens = ConfirmTokens(ttl=120, clock=lambda: now[0])
    token = tokens.mint("a1")
    now[0] += 121
    assert tokens.consume("a1", token) is False
    fresh = tokens.mint("a1")
    assert tokens.consume("a1", fresh) is True
    assert tokens.consume("a1", fresh) is False


def test_rejecting_needs_no_token_and_generic_approvals_are_unchanged(env) -> None:
    db, client = env
    on_screen = _pending(db, "send_note", {"allowed": ["send_note"]})
    assert _decide(client, on_screen, "REJECTED").status_code == 200
    assert SENT == []

    generic = _pending(db, "list_directory", {"requires_approval": ["list_directory"]})
    assert generic.on_screen_only is False
    assert _mint(client, generic.id).status_code == 400  # nothing to confirm on screen
    assert _decide(client, generic, "APPROVED").status_code == 200


def test_permission_engine_reason_names_the_effect(env) -> None:
    db, _ = env
    agent = AgentService(db).create_agent(AgentCreate(name="B", role="R", initial_version=AgentVersionCreate(
        system_prompt="T.", model_provider="confirm-scripted", model_name="s", tool_policy={"allowed": ["*"]})))
    version = AgentService(db).get_active_version(agent)
    decision, reason = PermissionEngine(db).evaluate_tool_request(version, "send_note", {}, execution_id=None)
    assert decision == "REVIEW" and "message" in reason


def test_neither_the_admin_command_nor_the_executor_skips_the_token(env, monkeypatch, capsys) -> None:
    """`jarvis admin approve` used to resume the execution directly, without a ConfirmToken."""
    from jarvis.cli import admin
    from jarvis.engine import facade
    from jarvis.engine.workflows.workflow_executor import StaticWorkflowExecutor

    db, _ = env
    approval = _pending(db, "send_note", {"allowed": ["send_note"]})
    with pytest.raises(confirm.ConfirmationRequired):
        StaticWorkflowExecutor(db).resume_execution(approval.execution_id, approval.id, "APPROVED")
    monkeypatch.setattr(facade, "SessionLocal", sessionmaker(bind=db.get_bind(), autoflush=False))
    admin.main(["approve", approval.id])
    assert "confirm it on the Jarvis desktop" in capsys.readouterr().out
    assert SENT == []
