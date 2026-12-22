"""The agent and one turn end to end: streaming, validation retry, fallback, cap and offline."""

from __future__ import annotations

from pydantic_ai.exceptions import ModelAPIError

from jarvis.engine.assistant.agent import AssistantAgent, build_history, build_system_prompt
from jarvis.engine.assistant.intents import Intent
from jarvis.engine.assistant.persona import get_persona
from jarvis.engine.assistant.service import accept_utterance, run_turn, wait_for_turn
from jarvis.engine.assistant.usage import record_usage
from jarvis.engine.models.usage import LlmUsage
from jarvis.kernel.config import settings
from jarvis.kernel.events import AssistantReply, UsageRecorded
from tests.engine.assistant import scripted

REPLY = "Good evening, sir. All systems are behaving themselves tonight."
CHAT = {"intent": "chat", "entities": {}, "confidence": 0.9, "reply": REPLY}


def _replies(bus, reply_id=None) -> list[AssistantReply]:
    return [e for e in bus.events if isinstance(e, AssistantReply) and (reply_id is None or e.reply_id == reply_id)]


def _turn(jarvis, factory, bus, text="Evening, Jarvis") -> list[AssistantReply]:
    accepted = accept_utterance(jarvis, text, background=False)
    return _replies(bus, accepted.reply_id)


def test_reply_streams_as_ordered_deltas_that_join_to_the_final_text(jarvis, factory, bus) -> None:
    scripted.SCRIPTS["primary"] = CHAT
    events = _turn(jarvis, factory, bus)
    assert [e.seq for e in events] == list(range(len(events)))
    assert len(events) > 3  # streamed in pieces, not one blob
    final = events[-1]
    assert final.done and all(not e.done for e in events[:-1])
    assert "".join(e.delta for e in events) == REPLY
    assert final.intent == "chat" and final.outcome == "" and not final.fallback and final.error is None


def test_turn_stores_both_messages_and_continues_the_conversation(jarvis, factory, bus) -> None:
    scripted.SCRIPTS["primary"] = CHAT
    first = accept_utterance(jarvis, "Evening, Jarvis", background=False)
    second = accept_utterance(jarvis, "And again", conversation_id=first.conversation_id, background=False)
    assert second.conversation_id == first.conversation_id
    messages = jarvis.conversation_messages(first.conversation_id)
    assert [m.role for m in messages] == ["user", "assistant", "user", "assistant"]
    assert messages[1].content == REPLY and messages[1].metadata_info["intent"] == "chat"


def test_background_turn_publishes_from_its_own_thread(jarvis, bus) -> None:
    scripted.SCRIPTS["primary"] = CHAT
    accepted = jarvis.assistant_utterance("Evening, Jarvis")
    assert wait_for_turn(accepted.reply_id, timeout=30)
    assert _replies(bus, accepted.reply_id)[-1].done


def test_history_and_prompt_carry_persona_memory_and_ist_time(jarvis) -> None:
    from datetime import datetime, timezone

    prompt = build_system_prompt(get_persona(), {"global": [{"key": "city", "content": "Chennai", "importance": 1}]},
                                 now=datetime(2026, 12, 21, 3, 30, tzinfo=timezone.utc))
    assert "sir" in prompt and "city: Chennai" in prompt and "09:00 IST" in prompt
    history = build_history([("user", "a"), ("assistant", "b")] * 5)
    assert len(history) == 6


def test_the_model_is_asked_for_every_field_but_may_still_leave_one_out() -> None:
    assert Intent.model_json_schema()["required"] == ["intent", "entities", "confidence", "reply"]
    assert Intent.model_validate({"intent": "chat"}).entities == {}


def test_invalid_output_is_retried_once_then_becomes_unknown() -> None:
    scripted.SCRIPTS["primary"] = ['{"intent": "shop.checkout", "reply": "x"}', CHAT]
    result = AssistantAgent().understand("hello", system_prompt="s")
    assert result.intent.intent == "chat" and result.attempts[-1] == "retry"
    assert result.text == REPLY

    scripted.SCRIPTS["primary"] = ['{"intent": "nonsense"}']
    result = AssistantAgent().understand("hello", system_prompt="s")
    assert result.intent.intent == "unknown" and result.error is None


def test_primary_failure_falls_back_without_an_error(jarvis, factory, bus) -> None:
    scripted.SCRIPTS["primary"] = ModelAPIError("primary-model", "503 overloaded")
    scripted.SCRIPTS["backup"] = CHAT
    events = _turn(jarvis, factory, bus)
    final = events[-1]
    assert final.fallback and final.error is None and final.outcome == ""
    assert "".join(e.delta for e in events) == REPLY
    row = jarvis.db.query(LlmUsage).one()
    assert row.provider == "backup" and row.fallback and "overloaded" in row.fallback_reason


def test_missing_primary_provider_falls_back(monkeypatch) -> None:
    scripted.SCRIPTS["backup"] = CHAT
    result = AssistantAgent(provider="not-configured", fallback="backup").understand("hi", system_prompt="s")
    assert result.fallback and result.provider == "backup" and "not-configured" in result.fallback_reason


def test_cap_sends_the_turn_to_the_fallback_and_says_so(jarvis, factory, bus, monkeypatch) -> None:
    monkeypatch.setattr(settings, "ASSISTANT_MONTHLY_CAP_INR", 1.0)
    record_usage(jarvis.db, provider="primary", model="primary-model", input_tokens=10_000, output_tokens=0)  # Rs 1
    scripted.SCRIPTS["primary"] = ModelAPIError("primary-model", "must not be called")
    scripted.SCRIPTS["backup"] = CHAT
    final = _turn(jarvis, factory, bus)[-1]
    assert final.fallback and final.error is None
    assert final.outcome == get_persona().line("cap_reached")
    assert all(provider == "backup" for provider, _ in scripted.CALLS)
    usage = [e for e in bus.events if isinstance(e, UsageRecorded)][-1]
    assert usage.provider == "backup" and usage.cap_reached and usage.fallback


def test_no_model_answering_gives_the_offline_line(jarvis, factory, bus) -> None:
    scripted.SCRIPTS["primary"] = ModelAPIError("primary-model", "down")
    scripted.SCRIPTS["backup"] = ModelAPIError("backup-model", "down too")
    events = _turn(jarvis, factory, bus)
    final = events[-1]
    assert final.done and final.error and "down" in final.error
    assert "".join(e.delta for e in events) == get_persona().line("offline")
    assert jarvis.db.query(LlmUsage).count() == 0


def test_no_fallback_configured_and_primary_down_is_offline_too() -> None:
    scripted.SCRIPTS["primary"] = ModelAPIError("primary-model", "down")
    result = AssistantAgent(provider="primary", fallback="").understand("hi", system_prompt="s")
    assert result.error and result.intent.intent == "unknown"


def test_run_turn_always_ends_with_a_final_event(factory, bus, monkeypatch) -> None:
    from jarvis.engine.assistant import service

    def boom(*_args, **_kwargs):
        raise RuntimeError("persona exploded")

    monkeypatch.setattr(service, "get_persona", boom)
    final = run_turn(factory, bus, "no-such-conversation", "r1", "hi")
    assert final.done and final.error
    assert _replies(bus, "r1")[-1] == final
