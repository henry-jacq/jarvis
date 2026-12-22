"""Turning connector data into what the HUD shows: no Qt, no network."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
import segno

from jarvis.desktop.assistant import Reply, spoken_outcome
from jarvis.desktop.connectors import (
    QrCode,
    activity_view,
    approval_view,
    details_view,
    qr_code,
    result_view,
    switch_is_on,
    visible,
    when_label,
)
from jarvis.kernel.events import ApprovalRequested, AssistantReply, ConnectorResult, PreviewField, ResultItem

NOW = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)  # 14:30 IST


@pytest.mark.parametrize(("raw", "shown"), [
    ("plain text", "plain text"),
    ("moc.live\u202e@evil.com", "moc.live‹U+202E›@evil.com"),  # right-to-left override
    ("a\u2066b\u2069", "a‹U+2066›b‹U+2069›"),
    ("pri\u200bya@example.com", "pri‹U+200B›ya@example.com"),  # zero-width space
    ("a\u200db", "a‹U+200D›b"),  # a joiner has no business between Latin letters
    ("x\x00\x1b[0m\x85", "x‹U+0000›‹U+001B›[0m‹U+0085›"),
    ("a\u3164b", "a‹U+3164›b"),  # a "letter" that draws nothing
    ("line\u2028two", "line‹U+2028›two"),
    ("क्\u200dष 👩\u200d💻 नमस्ते", "क्\u200dष 👩\u200d💻 नमस्ते"),  # joiners that scripts and emoji need stay
])
def test_hidden_characters_are_written_out(raw: str, shown: str) -> None:
    assert visible(raw) == shown
    assert visible(raw, lines=True) == shown


def test_line_breaks_stay_only_where_there_is_room() -> None:
    assert visible("a\r\nb\tc", lines=True) == "a\nb\tc"
    assert visible("a\nb") == "a ⏎ b"
    assert visible("a\rb", lines=True) == "a‹U+000D›b"


@pytest.mark.parametrize(("when", "label"), [
    (NOW, "Today 14:30"),
    (NOW.replace(tzinfo=None), "Today 14:30"),  # the database's naive times are UTC
    (NOW + timedelta(hours=10), "Tomorrow 00:30"),  # the date is IST's, not UTC's
    (NOW - timedelta(days=1), "Yesterday 14:30"),
    (NOW + timedelta(days=2), "Thu 24 Dec 14:30"),
    (NOW + timedelta(days=14), "Tue 5 Jan 2027 14:30"),
    (None, ""),
])
def test_times_are_in_ist(when: datetime | None, label: str) -> None:
    assert when_label(when, NOW) == label


def matrix_from(code: QrCode) -> list[list[int]]:
    grid = [[0] * code["size"] for _ in range(code["size"])]
    for x, y, width in code["runs"]:
        for i in range(x, x + width):
            assert grid[y][i] == 0  # runs never overlap
            grid[y][i] = 1
    return grid


@pytest.mark.parametrize("link", ["https://example.com", "https://example.com/search?from=Bengaluru&to=Chennai"])
def test_the_qr_code_is_segnos(link: str) -> None:
    assert matrix_from(qr_code(link)) == [[int(bool(v)) for v in row] for row in segno.make(link, micro=False).matrix]


@pytest.mark.parametrize("link", ["http://example.com", "tel:+911234567890", "WIFI:S:x;;", "",
                                  "https://example.com/?q=" + "a" * 700, "https://example.com/?q=" + "a" * 4000])
def test_no_code_for_other_schemes_or_very_long_links(link: str) -> None:
    assert qr_code(link) == {}


def test_an_approval_keeps_every_field_and_the_whole_body() -> None:
    to = ", ".join(f"person{i}@example.com" for i in range(40))
    body = "line\n" * 500
    view = approval_view(ApprovalRequested(
        approval_id="a", execution_id="e", request_type="T", tool_name="email_send", on_screen_only=True,
        summary="to: person0…", title="Send this email?", body=body, expires_at=NOW,
        fields=[PreviewField(label="To", value=to), PreviewField(label="Subject", value="<b>Hi</b>\u202e")],
    ))
    assert view["hasPreview"] and view["title"] == "Send this email?" and view["summary"] == ""
    assert view["fields"] == [{"label": "To", "value": to}, {"label": "Subject", "value": "<b>Hi</b>‹U+202E›"}]
    assert view["body"] == body and view["expires"] == "14:30 IST"


def test_an_approval_without_a_preview_keeps_the_summary() -> None:
    view = approval_view(ApprovalRequested(approval_id="a", execution_id="e", request_type="T", node_key="review",
                                           summary="to: Asha"))
    assert not view["hasPreview"] and view["summary"] == "to: Asha"
    assert view["label"] == "step review" and view["expires"] == ""


def test_a_result_shows_its_line_only_when_no_reply_carries_it() -> None:
    result = ConnectorResult(connector_id="c", action="c_list", title="Today", text="One event, sir.",
                             items=[ResultItem(title="Dentist\u202e", detail="Room\n2", when=NOW)])
    view = result_view(result)
    assert view["text"] == "" and view["qr"] == {} and view["timed"]
    assert view["rows"][0]["title"] == "Dentist‹U+202E›" and view["rows"][0]["detail"] == "Room\n2"
    assert result_view(result.model_copy(update={"execution_id": "e1"}))["text"] == "One event, sir."


def test_details_mark_the_actions_that_need_nothing_more() -> None:
    view = details_view({"hosts": ["api.example.com"], "actions": [
        {"name": "x_list", "title": "List", "effect": "none", "input_schema": {"properties": {"n": {}}}},
        {"name": "x_send", "title": "Send", "effect": "message", "input_schema": {"required": ["to"]}},
    ]})
    assert [(a["name"], a["runnable"]) for a in view["actions"]] == [("x_list", True), ("x_send", False)]
    assert view["hosts"] == ["api.example.com"] and view["opens"] == []


def test_activity_rows_accept_times_as_text() -> None:
    rows = activity_view([{"at": "2020-01-02T03:04:05+00:00", "kind": "request", "summary": "GET x 200", "ok": False}])
    assert rows == [{"time": "Thu 2 Jan 2020 08:34", "kind": "request", "summary": "GET x 200", "ok": False}]


@pytest.mark.parametrize(("value", "on"), [("true", True), ("True", True), ("1", True), ("YES", True), ("false", False),
                                           ("0", False), ("", False)])
def test_the_switch_reads_the_stored_text(value: str, on: bool) -> None:
    assert switch_is_on(value) is on


@pytest.mark.parametrize(("text", "outcome", "extra", "spoken"), [
    ("One moment, sir.", "Two events today.", {}, "Two events today."),
    ("Volume at 40, sir.", "Volume at 40, sir.", {}, ""),  # the same line twice
    ("Certainly. Volume at 40, sir.", "volume at 40 sir", {}, ""),  # already said at the end
    ("Jobs, sir.", "jobs", {"intent": "hud.show_panel"}, ""),  # a panel id isn't speech
    ("", "Two events today.", {"private": True}, "Two events today."),
    ("That failed.", "Not sent.", {"error": "boom"}, ""),
    ("Hello.", "", {}, ""),
])
def test_an_outcome_is_spoken_once(text: str, outcome: str, extra: dict[str, str | bool], spoken: str) -> None:
    final = AssistantReply(conversation_id="c", reply_id="r", delta=text, done=True, outcome=outcome, **extra)
    assert spoken_outcome(Reply("r", chunks={0: text}, final=final)) == spoken
