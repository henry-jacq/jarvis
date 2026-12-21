"""Usage recording, cost in rupees, the IST summary, the cap and engine-wide recording."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from jarvis.engine.assistant.usage import (
    cap_reached, cost_inr, engine_usage_recorder, monthly_cap, record_usage, usage_summary,
)
from jarvis.engine.llm import LLMRequest, add_usage_listener, generate, remove_usage_listener
from jarvis.engine.models.usage import LlmUsage
from jarvis.kernel.config import Settings, settings
from jarvis.kernel.events import UsageRecorded


def test_cost_uses_the_price_table(monkeypatch) -> None:
    monkeypatch.setattr(settings, "LLM_PRICES_INR", {
        "gemini": {"input": 26.0, "output": 218.0},
        "gemini:gemini-2.5-pro": {"input": 110.0, "output": 870.0},
    })
    assert cost_inr("gemini", "gemini-2.5-flash", 1_000_000, 1_000_000) == 244.0
    assert cost_inr("Gemini", "gemini-2.5-pro", 1_000_000, 0) == 110.0
    assert cost_inr("ollama", "llama3.2", 5_000_000, 5_000_000) == 0.0


def test_default_prices_and_cap() -> None:
    defaults = Settings()
    assert defaults.LLM_PRICES_INR["gemini"]["input"] > 0 and defaults.LLM_PRICES_INR["ollama"]["output"] == 0
    assert defaults.ASSISTANT_MONTHLY_CAP_INR == 1000.0
    assert defaults.ASSISTANT_PROVIDER == "gemini" and defaults.ASSISTANT_FALLBACK_PROVIDER == "ollama"


@pytest.mark.parametrize("value", [0, "0", "", -5, None])
def test_cap_can_be_turned_off(value) -> None:
    assert Settings(ASSISTANT_MONTHLY_CAP_INR=value).ASSISTANT_MONTHLY_CAP_INR is None


def test_recording_publishes_usage_recorded(jarvis, bus) -> None:
    row = record_usage(jarvis.db, provider="primary", model="m", input_tokens=1000, output_tokens=500,
                       latency_ms=120, purpose="assistant", conversation_id="c1")
    assert row.cost_inr == pytest.approx(0.3)  # 1000 * 100 + 500 * 400 per million
    event = [e for e in bus.events if isinstance(e, UsageRecorded)][-1]
    assert (event.provider, event.model, event.input_tokens, event.output_tokens) == ("primary", "m", 1000, 500)
    assert event.cost_inr == pytest.approx(0.3) and not event.fallback


def test_summary_counts_today_and_month_in_ist(jarvis, monkeypatch) -> None:
    monkeypatch.setattr(settings, "ASSISTANT_MONTHLY_CAP_INR", 1.0)
    now = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)  # 01:30 IST on the 22nd
    db = jarvis.db
    for when, provider, tokens, fallback in [
        (datetime(2026, 12, 21, 19, 0, tzinfo=timezone.utc), "primary", 2000, False),  # 00:30 IST, 22nd: today
        (datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc), "primary", 4000, False),  # 23:30 IST, 21st
        (datetime(2026, 12, 21, 17, 0, tzinfo=timezone.utc), "backup", 9000, True),
        (datetime(2026, 11, 30, 17, 0, tzinfo=timezone.utc), "primary", 99000, False),  # 22:30 IST, Nov 30
    ]:
        db.add(LlmUsage(created_at=when, provider=provider, model=f"{provider}-model", input_tokens=tokens,
                        output_tokens=0, cost_inr=cost_inr(provider, "", tokens, 0), fallback=fallback))
    db.commit()
    summary = usage_summary(db, now=now)
    assert summary.today_calls == 1 and summary.today_inr == pytest.approx(0.2)
    assert summary.month_calls == 3 and summary.month_inr == pytest.approx(0.6)
    primary, backup = summary.by_provider
    assert (primary.provider, primary.calls, primary.input_tokens) == ("primary", 2, 6000)
    assert (backup.provider, backup.fallbacks, backup.cost_inr) == ("backup", 1, 0.0)
    assert summary.cap_inr == 1.0 and not summary.cap_reached
    monkeypatch.setattr(settings, "ASSISTANT_MONTHLY_CAP_INR", 0.5)
    assert cap_reached(db, now=now) and usage_summary(db, now=now).cap_reached


def test_no_cap_is_never_reached(jarvis, monkeypatch) -> None:
    monkeypatch.setattr(settings, "ASSISTANT_MONTHLY_CAP_INR", None)
    record_usage(jarvis.db, provider="primary", model="m", input_tokens=10**9)
    assert monthly_cap() is None and not cap_reached(jarvis.db)
    assert usage_summary(jarvis.db).cap_inr is None


def test_engine_calls_through_the_registry_are_recorded(factory, bus) -> None:
    recorder = engine_usage_recorder(factory)
    add_usage_listener(recorder)
    try:
        generate("mock", LLMRequest(prompt="Summarise this, please."))
    finally:
        remove_usage_listener(recorder)
    db = factory()
    try:
        row = db.query(LlmUsage).one()
        assert row.provider == "mock" and row.purpose == "engine" and row.output_tokens > 0 and row.cost_inr == 0
    finally:
        db.close()
