"""The intent suite (utterances.toml) and the Intent schema."""

from __future__ import annotations

import os
import time
import tomllib
from pathlib import Path

import keyring
import pytest
from pydantic import ValidationError

from jarvis.engine.assistant.agent import AssistantAgent, build_system_prompt
from jarvis.engine.assistant.intents import CONNECTOR_INTENTS, INTENTS, Intent, TaskEntities, entity_problem
from jarvis.engine.assistant.persona import get_persona
from jarvis.engine.assistant.router import Router
from jarvis.engine.assistant.timeparse import to_schedule_expression
from jarvis.engine.llm import reload_providers
from jarvis.kernel.config import settings
from tests.conftest import TEST_KEYRING
from tests.engine.assistant import scripted

SUITE = tomllib.loads((Path(__file__).parent / "utterances.toml").read_text(encoding="utf-8"))["utterance"]
CASES = {case["text"]: case for case in SUITE}


def _answer(text: str) -> dict:
    case = CASES[text]
    return {"intent": case["intent"], "entities": case.get("entities", {}), "confidence": 0.9,
            "reply": case.get("reply", "Right away, sir.")}


def test_the_suite_covers_every_intent() -> None:
    assert len(CASES) == len(SUITE), "an utterance is listed twice"
    assert {case["intent"] for case in SUITE} == set(INTENTS)
    assert all(to_schedule_expression(c["entities"]["when"]) == c["expression"]
               for c in SUITE if c["intent"] == "routine.create")


@pytest.mark.parametrize("case", SUITE, ids=[c["text"][:40] for c in SUITE])
def test_utterance_understood_and_routed_offline(case, jarvis) -> None:
    scripted.seed(jarvis)
    scripted.SCRIPTS["primary"] = _answer
    deltas: list[str] = []
    result = AssistantAgent().understand(case["text"], system_prompt=build_system_prompt(get_persona()),
                                         on_delta=deltas.append)
    assert result.error is None and not result.fallback
    assert result.intent.intent == case["intent"]
    assert result.intent.entities == case.get("entities", {})
    assert "".join(deltas) == result.text == result.intent.reply
    route = Router(jarvis, get_persona()).route(result.intent)
    if case["intent"] in CONNECTOR_INTENTS:
        assert route.action == CONNECTOR_INTENTS[case["intent"]]  # its own tests cover what it does
        return
    assert route.error is None, route.outcome
    if case["intent"] not in ("chat",):
        assert route.outcome
    if "expression" in case:
        assert route.data["expression"] == case["expression"]


def test_intent_schema_rejects_unknown_intents_and_checks_entities() -> None:
    with pytest.raises(ValidationError):
        Intent(intent="shop.checkout")
    with pytest.raises(ValidationError):
        Intent(intent="chat", confidence=1.5)
    task = Intent(intent="task.run", entities={"task": "Tidy up", "background": True})
    assert task.typed_entities() == TaskEntities(task="Tidy up", background=True)
    assert entity_problem(Intent(intent="routine.create", entities={"task": "x"})) == (None, "when")
    assert Intent(intent="chat").typed_entities() is None


# ── against the real model (owner sign-off) ─────────────────────────────────

@pytest.fixture
def real_models(monkeypatch):
    """The owner's configured providers and keys: the real keyring and default assistant settings."""
    keyring.core.init_backend()  # installs the detected OS backend (returns None)
    for name in ("ASSISTANT_PROVIDER", "ASSISTANT_FALLBACK_PROVIDER", "ASSISTANT_MODEL"):
        monkeypatch.setattr(settings, name, type(settings).model_fields[name].default)
    reload_providers()
    # Gemini's free tier allows 15 requests a minute; pace the suite so it stays under that.
    time.sleep(float(os.environ.get("JARVIS_LIVE_LLM_PACE_S", "4.5")))
    yield
    keyring.set_keyring(TEST_KEYRING)
    reload_providers()


@pytest.mark.live_llm
@pytest.mark.parametrize("case", SUITE, ids=[c["text"][:40] for c in SUITE])
def test_utterance_understood_by_the_real_model(case, real_models) -> None:
    result = AssistantAgent().understand(case["text"], system_prompt=build_system_prompt(get_persona()))
    assert result.error is None, result.error
    assert result.intent.intent == case["intent"], result.intent
    for key, expected in case.get("check", {}).items():
        assert expected.lower() in str(result.intent.entities.get(key, "")).lower(), result.intent.entities
    if "expression" in case:
        assert to_schedule_expression(str(result.intent.entities.get("when", ""))) == case["expression"]
    print(f"{result.provider}{' (fallback)' if result.fallback else ''}: {result.text}")


def test_a_panel_request_without_a_panel_is_filled_from_the_words() -> None:
    from jarvis.engine.assistant.agent import fill_from_utterance

    bare = Intent(intent="hud.show_panel", entities={}, confidence=0.9, reply="Right away, sir.")
    assert fill_from_utterance(bare, "Show me the jobs panel").entities == {"panel": "jobs"}
    assert fill_from_utterance(bare, "show me something").entities == {}
    named = Intent(intent="hud.show_panel", entities={"panel": "usage"}, confidence=0.9)
    assert fill_from_utterance(named, "open the jobs panel").entities == {"panel": "usage"}
