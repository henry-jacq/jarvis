"""Google Calendar through the single action path, with invented events. The clock says Tuesday
22 December 2026, 10:00 in India."""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from pydantic import JsonValue

from jarvis.engine.connectors import runtime
from jarvis.engine.connectors.google_calendar import SCOPES
from jarvis.engine.connectors.google_calendar.api import EVENTS_URL, MAX_PAGES
from jarvis.engine.connectors.google_calendar.dates import Span, length_words, when_words
from jarvis.engine.connectors.google_calendar.free_time import daily_windows, gaps
from jarvis.engine.connectors.google_calendar.new_event import AddArgs, event_id, exact_event
from jarvis.engine.models.executions import Execution, ExecutionApprovalRequest
from jarvis.engine.models.security import AuditEvent
from jarvis.kernel.events import ApprovalRequested, ConnectorResult
from jarvis.kernel.secrets import get_secret, set_secret
from tests.engine.connectors.conftest import MARKER, approve
from tests.engine.connectors.google import REFRESH, Clock, FakeGoogle, refused, signed_out, tokens

IST = ZoneInfo("Asia/Kolkata")
TODAY = date(2026, 12, 22)
TOKEN = "GOOGLE_CALENDAR_TOKEN"
DENTIST = {"title": "Dentist", "start": "2026-12-25T17:00", "minutes": 45, "place": "12 Lake Road"}


def event(start: str, end: str, title: str = "Meeting", **more: JsonValue) -> dict[str, JsonValue]:
    def when(text: str) -> dict[str, str]:
        return {"dateTime": text} if "T" in text else {"date": text}

    return {"id": f"id-{title}", "status": "confirmed", "summary": title, "start": when(start), "end": when(end),
            **more}


def page(*events: dict[str, JsonValue], **more: JsonValue) -> httpx.Response:
    return httpx.Response(200, json={"items": list(events), **more})


def problem(status: int, reason: str = "") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "message": MARKER, "errors": [{"reason": reason}]}})


class Desk:
    """The owner, signed in to a pretend Google calendar."""

    def __init__(self, jarvis, bus) -> None:
        self.jarvis, self.bus = jarvis, bus
        self.google, self.clock = FakeGoogle(), Clock()
        self.google.replies = [tokens(SCOPES[0])]
        set_secret(TOKEN, REFRESH)

    def ask(self, action: str, *replies: httpx.Response | Exception, **args: JsonValue):
        self.google.replies += replies
        return self.jarvis.run_connector_action(f"calendar_{action}", args, source="assistant")

    def add(self, *replies: httpx.Response | Exception, **args: JsonValue) -> ConnectorResult:
        """Ask to add an event, confirm it on the sheet and return what the HUD is told."""
        waiting = self.ask("add", *replies, **args)
        assert waiting.status == "waiting", waiting.text
        approve(self.jarvis, waiting)
        return self.bus.of(ConnectorResult)[-1]

    @property
    def sheet(self) -> dict[str, str]:
        return {field.label: field.value for field in self.bus.of(ApprovalRequested)[-1].fields}

    def calendar_requests(self) -> list[httpx.Request]:
        return [request for request in self.google.requests if str(request.url).startswith(EVENTS_URL)]


@pytest.fixture
def desk(jarvis, bus, monkeypatch):
    with signed_out(monkeypatch):
        desk = Desk(jarvis, bus)
        monkeypatch.setattr(runtime, "current", replace(
            runtime.current, open_link=lambda url: None, transport=desk.google.transport, now=desk.clock))
        yield desk


# ── what's on ────────────────────────────────────────────────────────────

def test_todays_events(desk) -> None:
    shown = desk.ask("list", page(event("2026-12-22T17:00:00+05:30", "2026-12-22T17:45:00+05:30", "Dentist",
                                        location="12 Lake Road")))
    assert shown.text == "1 event today, sir: Dentist at 17:00."
    [row] = shown.items
    assert (row.title, row.subtitle, row.ref) == ("Dentist", "to 17:45 · 12 Lake Road", "id-Dentist")
    assert row.when == datetime(2026, 12, 22, 11, 30, tzinfo=UTC) and shown.private

    [request] = desk.calendar_requests()
    asked = dict(request.url.params)
    assert request.method == "GET" and request.headers["Authorization"] == "Bearer invented-access"
    assert (asked["timeMin"], asked["timeMax"]) == ("2026-12-22T00:00:00+05:30", "2026-12-23T00:00:00+05:30")
    assert (asked["singleEvents"], asked["orderBy"], asked["maxAttendees"]) == ("true", "startTime", "1")
    assert "description" not in asked["fields"] and "email" not in asked["fields"]


def test_an_empty_calendar(desk) -> None:
    shown = desk.ask("list", httpx.Response(200, json={}), day="2026-12-23")
    assert (shown.status, shown.text, shown.items) == ("done", "Nothing on the calendar tomorrow, sir.", [])


def test_several_days_name_the_day_and_count_the_rest(desk) -> None:
    listed = [event(f"2026-12-{day}T09:00:00+05:30", f"2026-12-{day}T10:00:00+05:30", f"Class {day}")
              for day in (25, 26, 27, 28)]
    shown = desk.ask("list", page(*listed), day="2026-12-25", until="2026-12-28")
    assert shown.text == ("4 events from Friday 25 December to Monday 28 December, sir: Class 25 on Friday at 09:00, "
                          "Class 26 on Saturday at 09:00, Class 27 on Sunday at 09:00 and 1 more.")
    assert len(shown.items) == 4


def test_unusual_events_are_shown_in_indian_time(desk) -> None:
    shown = desk.ask("list", page(
        event("2026-12-22T14:00:00Z", "2026-12-22T15:00:00Z", "London call"),
        event("2026-12-21T22:00:00+05:30", "2026-12-22T02:00:00+05:30", "Party"),
        event("2026-12-22T23:00:00+05:30", "2026-12-23T06:00:00+05:30", "Night train"),
        event("2026-12-22", "2026-12-23", "Holiday"),
        event("2026-12-21", "2026-12-25", "  Trip\n to Goa "),
        event("2026-12-23", "2026-12-24", "Tomorrow only"),
        event("2026-12-22T12:00:00+05:30", "2026-12-22T13:00:00+05:30", "",
              attendees=[{"self": True, "responseStatus": "declined"}]),
        {"id": "gone", "status": "cancelled"},
    ))
    assert [(row.title, row.subtitle, row.when is None) for row in shown.items] == [
        ("Trip to Goa", "All day, Mon 21 Dec to Thu 24 Dec", True),
        ("Party", "to Tue 22 Dec 02:00", False),
        ("Holiday", "All day, Tue 22 Dec", True),
        ("(no title)", "to 13:00 · declined", False),
        ("London call", "to 20:30", False),
        ("Night train", "to Wed 23 Dec 06:00", False),
    ]
    assert "Trip to Goa (all day), Party until Tue 22 Dec 02:00, Holiday (all day) and 3 more" in shown.text


def test_every_page_is_read(desk) -> None:
    late = event("2026-12-22T18:00:00+05:30", "2026-12-22T19:00:00+05:30", "Late")
    early = event("2026-12-22T08:00:00+05:30", "2026-12-22T09:00:00+05:30", "Early")
    shown = desk.ask("list", page(late, nextPageToken="p2"), page(nextPageToken="p3"), page(early))
    assert [row.title for row in shown.items] == ["Early", "Late"]
    assert [request.url.params.get("pageToken") for request in desk.calendar_requests()] == [None, "p2", "p3"]


def test_endless_pages_are_refused_rather_than_cut_short(desk) -> None:
    shown = desk.ask("list", *[page(nextPageToken="again")] * MAX_PAGES)
    assert shown.status == "failed" and "fewer days" in shown.text and len(desk.calendar_requests()) == MAX_PAGES


@pytest.mark.parametrize(("args", "phrase"), [
    ({"day": "2026-12-25", "until": "2026-12-24"}, "a last day after the first"),
    ({"day": "2026-12-01", "until": "2027-01-01"}, "31 days or less"),
    ({"day": "someday"}, "I need day"),
    ({"day": 25}, "I need day"),
    ({"day": "25"}, "I need day"),
])
def test_days_that_make_no_sense_are_asked_about(desk, args, phrase) -> None:
    shown = desk.ask("list", **args)
    assert shown.status == "failed" and phrase in shown.text and desk.google.requests == []


@pytest.mark.parametrize(("reply", "phrase"), [
    (problem(403, "rateLimitExceeded"), "limiting requests"),
    (problem(403, "accessNotConfigured"), "API is off"),
    (problem(403, "insufficientPermissions"), "permission is missing"),
    (problem(403, "somethingNew"), "refused the request"),
    (problem(429), "limiting requests"),
    (problem(500), "Try again"),
    (httpx.Response(403, text=MARKER), "refused the request"),
    (httpx.Response(302, headers={"Location": "https://example.com/"}), "refused the request"),
    (httpx.Response(200, text=f"{{{MARKER}"), "couldn't read"),
    (httpx.Response(200, json={"items": [{"id": "1", "summary": MARKER}]}), "couldn't read"),
    (page(event("2026-12-22T17:00:00", "2026-12-22T18:00:00", MARKER)), "couldn't read"),  # which time zone?
    (httpx.ReadTimeout(MARKER), "couldn't reach Calendar"),
])
@pytest.mark.parametrize("action", ["list", "free"])
def test_a_failed_look_says_why_and_quotes_nothing(desk, caplog, action, reply, phrase) -> None:
    caplog.set_level(logging.DEBUG)
    shown = desk.ask(action, reply)
    assert shown.status == "failed" and phrase in shown.text and shown.items == []
    assert MARKER not in shown.model_dump_json() + caplog.text


def test_a_refused_access_token_is_replaced_once(desk) -> None:
    shown = desk.ask("list", problem(401), tokens(SCOPES[0], "second"), page())
    assert shown.status == "done"
    assert [r.headers["Authorization"] for r in desk.calendar_requests()] == ["Bearer invented-access", "Bearer second"]
    desk.google.requests.clear()
    assert desk.ask("list", problem(401), tokens(SCOPES[0]), problem(401)).status == "failed"
    assert len(desk.calendar_requests()) == 2


def test_a_sign_in_that_was_withdrawn_is_asked_for_again(desk) -> None:
    shown = desk.ask("list", problem(401), refused("invalid_grant"))
    assert shown.error == "sign-in needed" and "Connectors panel" in shown.text and get_secret(TOKEN) is None
    assert desk.ask("free").error == "sign-in needed"


# ── free time ────────────────────────────────────────────────────────────

def at(clock: str, day: date = TODAY) -> datetime:
    return datetime.combine(day, time.fromisoformat(clock), IST)


def span(start: str, end: str) -> Span:
    return Span(at(start), at(end))


@pytest.mark.parametrize(("busy", "free"), [
    ([], ["08:00-22:00"]),
    ([("10:00", "11:00")], ["08:00-10:00", "11:00-22:00"]),
    ([("12:00", "15:00"), ("09:00", "13:00"), ("12:30", "12:45")], ["08:00-09:00", "15:00-22:00"]),  # overlapping
    ([("10:00", "11:00"), ("11:00", "12:00")], ["08:00-10:00", "12:00-22:00"]),  # back to back
    ([("08:29", "21:30")], ["21:30-22:00"]),  # 29 minutes is too short, 30 is enough
    ([("06:00", "08:30"), ("21:45", "23:30")], ["08:30-21:45"]),  # past both edges
    ([("05:00", "06:00"), ("22:00", "23:00")], ["08:00-22:00"]),  # outside
    ([("00:00", "23:59")], []),
])
def test_gaps_between_busy_spans(busy, free) -> None:
    found = gaps([span(*taken) for taken in busy], span("08:00", "22:00"), timedelta(minutes=30))
    assert [f"{gap.start:%H:%M}-{gap.end:%H:%M}" for gap in found] == free


def test_the_hours_to_look_in_start_now() -> None:
    def windows(last: date, now: datetime) -> list[Span]:
        return daily_windows(TODAY, last, time(8), time(22), IST, now)

    tomorrow = TODAY + timedelta(days=1)
    whole = Span(at("08:00", tomorrow), at("22:00", tomorrow))
    assert windows(tomorrow, at("06:00")) == [span("08:00", "22:00"), whole]
    assert windows(tomorrow, at("15:30").astimezone(UTC)) == [span("15:30", "22:00"), whole]
    assert windows(TODAY, at("22:00")) == []


def test_free_time_today(desk) -> None:
    shown = desk.ask("free", page(
        event("2026-12-22T12:00:00+05:30", "2026-12-22T13:30:00+05:30"),
        event("2026-12-22T16:00:00+05:30", "2026-12-22T17:00:00+05:30", "Maybe", transparency="transparent"),
        event("2026-12-22T18:00:00+05:30", "2026-12-22T19:00:00+05:30", "No thanks",
              attendees=[{"self": True, "responseStatus": "declined"}]),
        event("2026-12-22T20:00:00+05:30", "2026-12-22T20:00:00+05:30", "A moment"),
        event("2026-12-22", "2026-12-23", "Birthday", transparency="transparent"),
    ))
    assert shown.text == "You're free today, sir: 10:00 to 12:00, 13:30 to 22:00."
    assert [(row.title, row.subtitle) for row in shown.items] == [
        ("10:00 to 12:00", "2 h"), ("13:30 to 22:00", "8 h 30 min")]


def test_a_busy_all_day_event_takes_the_whole_day(desk) -> None:
    shown = desk.ask("free", page(event("2026-12-24", "2026-12-25", "Leave")), day="2026-12-24", until="2026-12-25",
                     minutes=90, after="18:00", before="21:00")
    assert shown.text == ("You're free from Thursday 24 December to Friday 25 December, sir: "
                          "Friday 18:00 to 21:00.")


def test_no_free_time(desk) -> None:
    full = event("2026-12-22T07:00:00+05:30", "2026-12-22T23:00:00+05:30")
    assert desk.ask("free", page(full), minutes=90).text == "No 1 h 30 min gap today, sir."
    desk.clock.advance(hours=13)  # 23:00: the day is over, so there is nothing to ask Google
    desk.google.requests.clear()
    assert desk.ask("free").text == "No 30 min gap today, sir." and desk.google.requests == []


@pytest.mark.parametrize(("args", "phrase"), [
    ({"day": "2026-12-21"}, "already passed"),
    ({"after": "18:00", "before": "18:00"}, "later than the start"),
    ({"after": 18}, "I need after"),
    ({"minutes": 0}, "I need minutes"),
])
def test_impossible_free_time_questions(desk, args, phrase) -> None:
    shown = desk.ask("free", **args)
    assert shown.status == "failed" and phrase in shown.text and desk.google.requests == []


# ── adding ───────────────────────────────────────────────────────────────

def test_the_sheet_shows_everything_and_that_is_what_is_added(desk) -> None:
    title = "Dentist " + "and a very long reason " * 12 + "the end"
    added = desk.add(httpx.Response(200, text="not even json"), **{**DENTIST, "title": title})
    assert desk.sheet == {"Title": title, "Date": "Friday 25 December 2026", "Start": "17:00",
                          "End": "17:45 (45 min)", "Time zone": "Asia/Kolkata", "Place": "12 Lake Road"}
    assert added.ok and added.text == f"It's on the calendar, sir: {title}, Friday 25 December 2026 at 17:00."

    [request] = desk.calendar_requests()
    assert (request.method, dict(request.url.params)) == ("POST", {"sendUpdates": "none"})
    body = desk.google.body()
    assert 5 <= len(body["id"]) <= 1024 and set(body.pop("id")) <= set("0123456789abcdefghijklmnopqrstuv")
    assert body == {"summary": title, "location": "12 Lake Road",
                    "start": {"dateTime": "2026-12-25T17:00:00+05:30", "timeZone": "Asia/Kolkata"},
                    "end": {"dateTime": "2026-12-25T17:45:00+05:30", "timeZone": "Asia/Kolkata"}}


def test_nothing_is_added_before_it_is_confirmed(desk) -> None:
    waiting = desk.ask("add", **DENTIST)
    [asked] = desk.bus.of(ApprovalRequested)
    assert asked.on_screen_only and asked.title == "Add this to your calendar?" and desk.google.requests == []
    desk.jarvis.decide_approval(waiting.execution_id, waiting.approval_id, "REJECTED")
    assert desk.google.requests == []


@pytest.mark.parametrize(("args", "sheet", "start", "end"), [
    pytest.param({"start": "2026-12-31T22:00", "end": "2027-01-01T02:00"},
                 {"Date": "Thursday 31 December 2026", "Start": "22:00", "End": "Friday 1 January 2027, 02:00 (4 h)"},
                 {"dateTime": "2026-12-31T22:00:00+05:30", "timeZone": "Asia/Kolkata"},
                 {"dateTime": "2027-01-01T02:00:00+05:30", "timeZone": "Asia/Kolkata"}, id="past midnight"),
    pytest.param({"start": "2026-12-28T20:00", "minutes": 60, "time_zone": "Europe/London"},
                 {"Date": "Monday 28 December 2026", "Start": "20:00", "End": "21:00 (1 h)",
                  "Time zone": "Europe/London", "Start, your time": "Tuesday 29 December 2026, 01:30"},
                 {"dateTime": "2026-12-28T20:00:00+00:00", "timeZone": "Europe/London"},
                 {"dateTime": "2026-12-28T21:00:00+00:00", "timeZone": "Europe/London"}, id="another zone"),
    pytest.param({"start": "2026-12-28T09:00:00Z", "minutes": 30, "time_zone": "IST"},
                 {"Start": "14:30", "End": "15:00 (30 min)", "Time zone": "Asia/Kolkata"},
                 {"dateTime": "2026-12-28T14:30:00+05:30", "timeZone": "Asia/Kolkata"},
                 {"dateTime": "2026-12-28T15:00:00+05:30", "timeZone": "Asia/Kolkata"}, id="written with an offset"),
    pytest.param({"start": "2026-12-22", "all_day": True},
                 {"Date": "Tuesday 22 December 2026", "Length": "All day", "Shows as": "Free"},
                 {"date": "2026-12-22"}, {"date": "2026-12-23"}, id="all day, today"),
    pytest.param({"start": "2026-12-30T00:00", "end": "2027-01-01", "all_day": True},
                 {"Date": "Wednesday 30 December 2026 to Friday 1 January 2027", "Length": "3 days, all day"},
                 {"date": "2026-12-30"}, {"date": "2027-01-02"}, id="several whole days"),
])
def test_other_kinds_of_event(desk, args, sheet, start, end) -> None:
    assert desk.add(httpx.Response(200), title="Trip", **args).ok
    assert desk.sheet.items() >= sheet.items() and desk.sheet["Place"] == "None given"
    body = desk.google.body()
    assert (body["start"], body["end"]) == (start, end)
    assert body.get("transparency") == ("transparent" if args.get("all_day") else None)


@pytest.mark.parametrize(("change", "phrase"), [
    ({"title": " "}, "I need title"),
    ({"start": None}, "I need start"),
    ({"start": "next Friday"}, "I need start"),
    ({"start": 1798200000}, "I need start"),
    ({"start": "2026-12-25"}, "a start time"),
    ({"minutes": None}, "an end time or a length"),
    ({"minutes": None, "end": "2026-12-25"}, "an end time or a length"),
    ({"minutes": -5}, "I need minutes"),
    ({"minutes": 10**9}, "I need minutes"),
    ({"end": "2026-12-25T16:00"}, "an end after the start"),
    ({"end": "2026-12-25T17:00"}, "an end after the start"),
    ({"start": "2026-12-22T10:00"}, "already passed"),
    ({"start": "2025-12-25T17:00"}, "already passed"),
    ({"start": "2026-12-22T09:00", "time_zone": "Asia/Tokyo"}, "already passed"),
    ({"start": "2026-12-21", "all_day": True}, "already passed"),
    ({"start": "2026-12-25", "end": "2026-12-24", "all_day": True}, "a last day after the first"),
    ({"time_zone": "Mars/Olympus"}, "the time zone"),
    ({"time_zone": "../../secrets"}, "the time zone"),
    ({"time_zone": "Asia"}, "the time zone"),
    ({"guests": ["priya@example.com"]}, "I need guests"),
])
def test_what_is_missing_or_impossible_never_reaches_the_sheet(desk, change, phrase) -> None:
    args = {key: value for key, value in (DENTIST | change).items() if value is not None}
    refused_ = desk.ask("add", **args)
    assert refused_.status == "failed" and phrase in refused_.text
    assert desk.bus.of(ApprovalRequested) == [] and desk.google.requests == []


def test_signing_in_comes_before_the_sheet(desk, monkeypatch) -> None:
    monkeypatch.setattr("jarvis.engine.connectors.google_sign_in.get_secret", lambda name: None)
    assert desk.ask("add", **DENTIST).error == "sign-in needed" and desk.bus.of(ApprovalRequested) == []


@pytest.mark.parametrize(("reply", "phrase"), [
    (httpx.ReadTimeout("slow"), "can't be certain"),
    (httpx.WriteError("cut off"), "can't be certain"),
    (httpx.RemoteProtocolError("cut off"), "can't be certain"),
    (problem(500), "can't be certain"),
    (problem(503), "can't be certain"),
    (httpx.ConnectError("down"), "couldn't reach Calendar"),
    (httpx.ConnectTimeout("down"), "couldn't reach Calendar"),
    (problem(400, "invalid"), "refused the request"),
    (problem(403, "quotaExceeded"), "limiting requests"),
    (problem(429), "limiting requests"),
    (problem(409, "duplicate"), "added before"),
])
def test_a_failed_add_is_never_repeated(desk, reply, phrase) -> None:
    told = desk.add(reply, **DENTIST)
    assert not told.ok and phrase in told.text and len(desk.calendar_requests()) == 1


@pytest.mark.parametrize(("second", "phrase"), [
    (tokens(SCOPES[0]), "nothing was added"), (refused("invalid_grant"), "sign in")])
def test_a_refused_token_while_adding(desk, second, phrase) -> None:
    told = desk.add(problem(401), second, **DENTIST)
    assert phrase in told.text and len(desk.calendar_requests()) == 1


def test_a_refresh_that_times_out_means_nothing_was_added(desk) -> None:
    desk.google.replies = [httpx.ReadTimeout("slow")]
    told = desk.add(**DENTIST)
    assert "couldn't reach Google" in told.text and "certain" not in told.text and desk.calendar_requests() == []


def test_the_same_event_always_has_the_same_id() -> None:
    def made(**change: JsonValue) -> str:
        return event_id(exact_event(AddArgs.model_validate(DENTIST | change), Clock().now, "Asia/Kolkata"))

    assert made() == made(end="2026-12-25T17:45", time_zone="Asia/Kolkata") == made(start="2026-12-25T11:30Z")
    assert len({made(), made(title="Dentists"), made(minutes=60), made(place=""), made(start="2026-12-26T17:00")}) == 5


# ── private data ─────────────────────────────────────────────────────────

def test_nothing_from_the_calendar_is_kept_or_logged(desk, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    private = event("2026-12-22T17:00:00+05:30", "2026-12-22T18:00:00+05:30", MARKER, location=MARKER)
    assert MARKER in desk.ask("list", page(private)).text
    desk.add(httpx.Response(200, json=private), title=MARKER, start="2026-12-25T17:00", minutes=30, place=MARKER)
    desk.add(httpx.ReadTimeout(MARKER), title=MARKER, start="2026-12-25T18:00", minutes=30)
    desk.jarvis.db.expire_all()
    rows = [{column.name: getattr(row, column.name) for column in model.__table__.columns}
            for model in (Execution, ExecutionApprovalRequest, AuditEvent) for row in desk.jarvis.db.query(model)]
    assert MARKER not in json.dumps(rows, default=str) + caplog.text
    contacted = {entry.summary for entry in desk.jarvis.connector_activity("calendar") if entry.kind == "request"}
    assert "POST www.googleapis.com/calendar/v3/calendars/primary/events → 200" in contacted


@pytest.mark.parametrize("source", ["mcp", "agent"])
def test_a_model_never_sees_the_calendar(desk, source) -> None:
    refused_ = desk.jarvis.run_connector_action("calendar_list", {}, source=source)
    assert refused_.error == "private" and desk.google.requests == []


# ── wording ──────────────────────────────────────────────────────────────

def test_days_and_lengths_in_words() -> None:
    def words(offset: int) -> str:
        day = TODAY + timedelta(days=offset)
        return when_words(day, day, TODAY)

    assert [words(offset) for offset in (-1, 0, 1, 2)] == ["yesterday", "today", "tomorrow", "on Thursday 24 December"]
    assert [length_words(timedelta(minutes=m)) for m in (5, 60, 95, 1440)] == ["5 min", "1 h", "1 h 35 min", "24 h"]


def test_a_length_counts_real_time_across_a_clock_change() -> None:
    london = ZoneInfo("Europe/London")  # clocks go forward at 01:00 on 28 March 2027
    night = Span(datetime(2027, 3, 28, 0, 0, tzinfo=london), datetime(2027, 3, 28, 6, 0, tzinfo=london))
    assert night.length == timedelta(hours=5)
