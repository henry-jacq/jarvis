"""Each intent reaches the right facade call, on temporary SQLite, with a persona outcome line."""

from __future__ import annotations

import pytest

from jarvis.engine.assistant import router as router_module
from jarvis.engine.assistant.intents import CONNECTOR_INTENTS, INTENTS, Intent
from jarvis.engine.assistant.persona import get_persona
from jarvis.engine.assistant.router import EFFECTS, Router
from jarvis.engine.models.jobs import Schedule
from jarvis.engine.models.memory import GlobalMemory
from tests.engine.assistant import scripted


@pytest.fixture
def seeded(jarvis):
    return scripted.seed(jarvis)


def route(jarvis, intent: str, **entities):
    return Router(jarvis, get_persona()).route(Intent(intent=intent, entities=entities), conversation_id="c1")


def line(template: str, /, **values) -> str:
    return get_persona().line(template, **values)


def test_every_intent_has_an_effect_and_a_handler() -> None:
    own = set(INTENTS) - set(CONNECTOR_INTENTS)  # a connector's manifest declares its effects
    assert set(EFFECTS) == own
    assert all(hasattr(Router, "_" + name.replace(".", "_")) for name in own)


def test_chat_only_replies_and_unknown_asks_again(jarvis) -> None:
    assert route(jarvis, "chat").outcome == "" and route(jarvis, "chat").action is None
    assert route(jarvis, "unknown").outcome == line("fallback")


def test_show_panel_names_the_panel(jarvis) -> None:
    result = route(jarvis, "hud.show_panel", panel="Jobs")
    assert result.panel == "jobs" and result.outcome == line("panel_shown", panel="Jobs")
    assert route(jarvis, "hud.show_panel", panel="usage").panel == "usage"
    missing = route(jarvis, "hud.show_panel", panel="cockpit")
    assert missing.panel is None and missing.outcome == line("panel_unknown", panel="cockpit")


def test_jobs_list_status_and_cancel(jarvis, seeded) -> None:
    listed = route(jarvis, "job.list")
    assert listed.action == "list_jobs" and "Index the docs" in listed.outcome
    assert route(jarvis, "job.list", status="failed").outcome == line("jobs_none")
    status = route(jarvis, "job.status", job="docs")
    assert status.action == "get_job" and status.data["job_id"] == seeded["job_id"]
    assert route(jarvis, "job.status", job=seeded["job_id"]).data["job_id"] == seeded["job_id"]
    assert route(jarvis, "job.status", job="nothing like it").outcome == line("job_not_found")
    cancelled = route(jarvis, "job.cancel")  # no reference: the latest job
    assert cancelled.action == "cancel_job" and cancelled.outcome == line("job_cancelled", title="Index the docs")
    assert jarvis.get_job(seeded["job_id"]).status == "CANCELLED"


def test_task_runs_now_or_in_the_background(jarvis, seeded) -> None:
    now = route(jarvis, "task.run", task="Say hello")
    assert now.action == "run_task" and now.data["status"] == "COMPLETED"
    assert now.outcome.startswith(line("task_done", result="").rstrip())
    later = route(jarvis, "task.run", task="Research everything", background=True)
    assert later.action == "submit_job" and later.outcome == line("task_queued")
    assert jarvis.get_job(later.data["job_id"]).status in ("PENDING", "QUEUED")


def test_task_without_an_agent_fails_in_one_line(jarvis) -> None:
    result = route(jarvis, "task.run", task="Say hello")
    assert result.error and result.outcome.startswith(line("failed", reason="").rstrip())


def test_routine_becomes_an_ist_schedule(jarvis, seeded) -> None:
    result = route(jarvis, "routine.create", task="Summarise my notes", when="every weekday at 9")
    assert result.action == "create_schedule"
    schedule = jarvis.db.get(Schedule, result.data["schedule_id"])
    assert schedule.schedule_expression == "cron:0 9 * * 1-5" and schedule.timezone == "Asia/Kolkata"
    assert schedule.agent_id == seeded["agent_id"] and schedule.task_input["task"] == "Summarise my notes"
    assert result.outcome == line("routine_created", name="Summarise my notes", when="every weekday at 9")
    assert route(jarvis, "routine.create", task="x", when="whenever").outcome == line("routine_unparsed")


def test_remember_and_forget(jarvis) -> None:
    saved = route(jarvis, "memory.remember", key="city", content="Chennai")
    assert saved.action == "propose_memory" and saved.outcome == line("remembered")
    memory = jarvis.db.query(GlobalMemory).filter_by(key="city").one()
    assert memory.content == "Chennai" and memory.provenance["conversation_id"] == "c1"
    assert route(jarvis, "memory.forget", key="city").outcome == line("forgotten")
    assert jarvis.db.query(GlobalMemory).filter_by(key="city").count() == 0
    assert route(jarvis, "memory.forget", key="city").outcome == line("memory_not_found", key="city")


def test_approvals_status_and_connectors(jarvis, seeded) -> None:
    assert route(jarvis, "approval.list").outcome == line("approvals_none")
    status = route(jarvis, "system.status")
    assert status.action == "status" and status.outcome == line(
        "status", agents=1, jobs=1, pending=1, approvals=0, routines=0)
    assert route(jarvis, "connector.request", connector="email").outcome == line(
        "connector_not_set_up", connector="email")


def test_missing_entities_are_asked_for(jarvis) -> None:
    assert route(jarvis, "routine.create", task="x").outcome == line("missing", what="when")


def test_effectful_intents_are_never_carried_out(jarvis, seeded, monkeypatch) -> None:
    monkeypatch.setitem(router_module.EFFECTS, "job.cancel", "irreversible")
    result = route(jarvis, "job.cancel", job="docs")
    assert result.outcome == line("confirm") and result.action is None
    assert jarvis.get_job(seeded["job_id"]).status != "CANCELLED"


def test_facade_forget_memory_scopes(jarvis) -> None:
    assert jarvis.forget_memory("nothing") is False
    with pytest.raises(ValueError):
        jarvis.forget_memory("k", scope="agent")
    with pytest.raises(ValueError):
        jarvis.forget_memory("k", scope="planet")
