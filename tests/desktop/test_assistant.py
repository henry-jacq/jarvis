"""Joining streamed replies, the show_panel convention and the usage view: no Qt needed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from jarvis.desktop.assistant import AskRequested, ReplyAssembler, panel_from_outcome, plain
from jarvis.desktop.ui.bridge import usage_view
from jarvis.engine.schemas.assistant import ProviderUsage, UsageSummary
from jarvis.kernel.events import AssistantReply, event_from_json, event_to_json


def delta(reply_id: str, seq: int, text: str = "", done: bool = False, **final) -> AssistantReply:  # noqa: ANN003
    return AssistantReply(conversation_id="c1", reply_id=reply_id, seq=seq, delta=text, done=done, **final)


def test_deltas_join_in_seq_order_even_out_of_order() -> None:
    joiner = ReplyAssembler()
    joiner.add(delta("r1", 2, " sir"))
    joiner.add(delta("r1", 0, "Done"))
    reply, finished = joiner.add(delta("r1", 3, ".", done=True, intent="chat"))
    assert finished and reply.done
    assert reply.text == "Done sir."  # seq 1 hasn't arrived yet
    joiner.add(delta("r1", 1, ","))
    assert joiner.get("r1").text == "Done, sir."


def test_duplicate_events_are_ignored() -> None:
    joiner = ReplyAssembler()
    joiner.add(delta("r1", 0, "Hello"))
    joiner.add(delta("r1", 0, "Hello"))
    _, first = joiner.add(delta("r1", 1, "", done=True))
    _, again = joiner.add(delta("r1", 1, "", done=True))
    assert joiner.get("r1").text == "Hello"
    assert first and not again  # finishing happens once


def test_interleaved_replies_stay_apart() -> None:
    joiner = ReplyAssembler()
    for event in (delta("a", 0, "one"), delta("b", 0, "uno"), delta("a", 1, " two"), delta("b", 1, " dos"),
                  delta("b", 2, done=True, fallback=True), delta("a", 2, done=True, error="Gemini timed out")):
        joiner.add(event)
    a, b = joiner.get("a"), joiner.get("b")
    assert (a.text, a.error, a.fallback) == ("one two", "Gemini timed out", False)
    assert (b.text, b.error, b.fallback) == ("uno dos", "", True)


def test_show_panel_outcome_names_the_panel() -> None:
    assert panel_from_outcome("jobs") == "jobs"
    assert panel_from_outcome(" Usage ") == "usage"
    assert panel_from_outcome("Opened the connectors panel.") == "connectors"
    assert panel_from_outcome("the moon") is None


def test_desktop_events_never_come_from_the_wire() -> None:
    with pytest.raises(ValueError, match="Unknown event type"):
        event_from_json(event_to_json(AskRequested(text="hi")))


def test_usage_view_with_and_without_a_cap() -> None:
    assert usage_view(None)["loaded"] is False
    summary = UsageSummary(today_inr=12.5, month_inr=150.0, today_calls=3, month_calls=40, cap_inr=200.0,
                           by_provider=[ProviderUsage(provider="gemini", model="gemini-2.5-flash", calls=40,
                                                      input_tokens=900, output_tokens=100, cost_inr=150.0,
                                                      fallbacks=2)])
    view = usage_view(plain(summary))
    assert view["hasCap"] and view["capFraction"] == 0.75 and not view["capReached"]
    assert view["providers"] == [{"provider": "gemini", "model": "gemini-2.5-flash", "calls": 40, "tokens": 1000,
                                  "costInr": 150.0, "fallbacks": 2}]
    uncapped = usage_view(plain(SimpleNamespace(**{**summary.model_dump(), "cap_inr": None, "by_provider": []})))
    assert uncapped["hasCap"] is False and uncapped["capFraction"] == 0.0
