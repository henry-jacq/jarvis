"""Google Calendar: what's on, when there's time, and adding an event once it is confirmed.

It works on the owner's main calendar and asks Google for one permission, `calendar.events.owned`
("See, create, change, and delete events on Google calendars you own"). Google has none that
allows only reading and adding. It has no guests, no editing and no deleting.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, time, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from pydantic import BeforeValidator, Field

from jarvis.engine.connectors.base import (
    ActionResult,
    ActionSpec,
    Args,
    Connector,
    ConnectorContext,
    ConnectorError,
    Manifest,
    NeedsDetail,
    NeedsSignIn,
    Preview,
    Say,
    Status,
)
from jarvis.engine.connectors.google_calendar.api import API_HOST, CalendarApi, Event
from jarvis.engine.connectors.google_calendar.dates import Span, length_words, short_day, when_words, whole_days
from jarvis.engine.connectors.google_calendar.free_time import daily_windows, gaps
from jarvis.engine.connectors.google_calendar.new_event import AddArgs, exact_event, google_event, preview, when_added
from jarvis.engine.connectors.google_sign_in import SIGN_IN_HOST, TOKEN_HOST, GoogleSignIn
from jarvis.engine.policy.effects import ToolEffect
from jarvis.kernel.events import ConnectorState, ResultItem

SCOPES = ("https://www.googleapis.com/auth/calendar.events.owned",)
#: When the owner can be expected to be up, unless they name other hours.
WAKING, SLEEPING = time(8), time(22)
MAX_DAYS = 31
SPOKEN_ITEMS = 3
SPOKEN_TITLE = 60


def _written_out(value: object) -> object:
    """Pydantic would read a bare number as seconds since 1970, which nobody asking for a day means."""
    if isinstance(value, int | float) or (isinstance(value, str) and value.strip().isdigit()):
        raise ValueError("write it out")
    return value


Day = Annotated[date, BeforeValidator(_written_out)]
Clock = Annotated[time, BeforeValidator(_written_out)]


class ListArgs(Args):
    #: The first day; today when absent.
    day: Day | None = None
    #: The last day; the same day when absent.
    until: Day | None = None


class FreeArgs(ListArgs):
    #: The shortest gap worth mentioning.
    minutes: int = Field(default=30, gt=0, le=24 * 60)
    after: Clock = WAKING
    before: Clock = SLEEPING


class GoogleCalendarConnector(Connector):
    manifest = Manifest(
        id="calendar",
        name="Calendar",
        description="Your main Google calendar: what's on, free time and new events.",
        tier="api",
        auth="google",
        hosts=(API_HOST, TOKEN_HOST),
        opens=(SIGN_IN_HOST,),
        actions=(
            ActionSpec(
                "list", "List events", "List the events on a day or over several days.", ListArgs,
                private=True, kind="search", intent="calendar.list",
                guide="Say what is on the user's calendar. entities: {day?: the first day as YYYY-MM-DD, omit for "
                      "today; until?: the last day as YYYY-MM-DD, for a stretch such as a week}"),
            ActionSpec(
                "free", "Find free time", "Find gaps in the calendar on a day or over several days.", FreeArgs,
                private=True, kind="search", intent="calendar.free",
                guide="Find when the user is free or has a gap. entities: {day?: the first day as YYYY-MM-DD, omit "
                      "for today; until?: the last day as YYYY-MM-DD; minutes?: how long they need; after?, before?: "
                      "HH:MM, only if they name a part of the day}"),
            ActionSpec(
                "add", "Add an event", "Add an event to the calendar, without guests.", AddArgs,
                # Jarvis can't delete events, so it can't undo this.
                effect=ToolEffect.IRREVERSIBLE, private=True, intent="calendar.add",
                guide="Put one event, meeting or appointment on the user's calendar. entities: {title; start: "
                      "YYYY-MM-DDTHH:MM, or only YYYY-MM-DD if they gave no time; end?: the same, with the next date "
                      "if it passes midnight; minutes?: its length; all_day?: true for a whole day; place?; "
                      "time_zone?: an IANA name, only if they name another zone}. Never guess a time or a length: "
                      "leave out what they didn't say."),
        ),
    )

    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self._sign_in = GoogleSignIn(self.manifest.id, SCOPES, ctx)
        self._api = CalendarApi(ctx, self._sign_in)
        self._zone = ZoneInfo(ctx.timezone)

    def status(self) -> Status:
        return self._sign_in.status()

    def authenticate(self) -> str:
        return self._sign_in.start()

    def disconnect(self) -> None:
        self._sign_in.disconnect()

    # ── adding ───────────────────────────────────────────────────────────

    def prepare(self, action: ActionSpec, args: Args) -> Args:
        if not isinstance(args, AddArgs):
            return args
        if self.status().state is not ConnectorState.CONNECTED:
            raise NeedsSignIn("Sign in to Google first.")  # now, rather than after the confirmation
        return exact_event(args, self.ctx.now(), self.ctx.timezone)

    def preview(self, action: ActionSpec, args: Args) -> Preview:
        return preview(args, self.ctx.timezone) if isinstance(args, AddArgs) else super().preview(action, args)

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        if not isinstance(args, AddArgs):
            return super().act(action, args)
        self._api.insert(google_event(args))
        return ActionResult(Say("calendar_added", {"title": args.title, "when": when_added(args)}), title="Added")

    # ── looking ──────────────────────────────────────────────────────────

    def search(self, action: ActionSpec, args: Args) -> ActionResult:
        if isinstance(args, FreeArgs):
            return self._free(args)
        if isinstance(args, ListArgs):
            return self._list(args)
        return super().search(action, args)

    def _list(self, args: ListArgs) -> ActionResult:
        first, last = asked_days(args, self._today())
        events = self._api.events(whole_days(first, last, self._zone), self._zone)
        when = when_words(first, last, self._today())
        title = f"Calendar {when}"
        if not events:
            return ActionResult(Say("calendar_none", {"when": when}), title=title)
        count = "1 event" if len(events) == 1 else f"{len(events)} events"
        spoken = _spoken([_event_words(event, first, last) for event in events])
        return ActionResult(Say("calendar_listed", {"events": count, "when": when, "summary": spoken}), title=title,
                            items=[_event_row(event) for event in events])

    def _free(self, args: FreeArgs) -> ActionResult:
        first, last = asked_days(args, self._today())
        if last < self._today():
            raise ConnectorError("that day has already passed.")
        if args.before <= args.after:
            raise NeedsDetail("an end time later than the start time")
        shortest = timedelta(minutes=args.minutes)
        windows = daily_windows(first, last, args.after, args.before, self._zone, self.ctx.now())
        busy = self._busy(windows)
        free = [gap for window in windows for gap in gaps(busy, window, shortest)]
        return self._free_result(free, shortest, first, last)

    def _free_result(self, free: Sequence[Span], shortest: timedelta, first: date, last: date) -> ActionResult:
        when = when_words(first, last, self._today())
        title = f"Free {when}"
        if not free:
            return ActionResult(Say("calendar_full", {"length": length_words(shortest), "when": when}), title=title)
        spoken = _spoken([_gap_words(gap, name_day=first != last) for gap in free])
        return ActionResult(Say("calendar_free", {"when": when, "summary": spoken}), title=title,
                            items=[ResultItem(title=_gap_words(gap), subtitle=length_words(gap.length),
                                              when=gap.start) for gap in free])

    def _busy(self, windows: Sequence[Span]) -> list[Span]:
        """What takes up time. An all-day event does only if Google shows it as busy: a birthday doesn't."""
        if not windows:
            return []
        events = self._api.events(Span(windows[0].start, windows[-1].end), self._zone)
        return [event.span for event in events if event.busy and event.span.length]

    def _today(self) -> date:
        return self.ctx.now().astimezone(self._zone).date()


def asked_days(args: ListArgs, today: date) -> tuple[date, date]:
    """The first and last day asked about."""
    first = args.day or today
    last = args.until or first
    if last < first:
        raise NeedsDetail("a last day after the first")
    if (last - first).days >= MAX_DAYS:
        raise NeedsDetail(f"a stretch of {MAX_DAYS} days or less")
    return first, last


# ── wording ──────────────────────────────────────────────────────────────

def _spoken(parts: Sequence[str]) -> str:
    """The first few, and how many more there are."""
    more = len(parts) - SPOKEN_ITEMS
    listed = ", ".join(parts[:SPOKEN_ITEMS])
    return f"{listed} and {more} more" if more > 0 else listed


def _event_words(event: Event, first: date, last: date) -> str:
    title = event.title if len(event.title) <= SPOKEN_TITLE else f"{event.title[:SPOKEN_TITLE - 1]}…"
    start = event.span.start
    if start.date() < first and not event.all_day:
        return f"{title} until {_end_words(event.span)}"
    day = f" on {start:%A}" if last > first else ""
    return f"{title}{day} (all day)" if event.all_day else f"{title}{day} at {start:%H:%M}"


def _event_row(event: Event) -> ResultItem:
    notes = [_all_day_words(event.span) if event.all_day else f"to {_end_words(event.span)}", event.place,
             "declined" if event.declined else ""]
    return ResultItem(title=event.title, subtitle=" · ".join(note for note in notes if note),
                      when=None if event.all_day else event.span.start, ref=event.id)


def _all_day_words(span: Span) -> str:
    first, last = span.start.date(), (span.end - timedelta(days=1)).date()
    return f"All day, {short_day(first)}" + (f" to {short_day(last)}" if last > first else "")


def _end_words(span: Span) -> str:
    same_day = span.end.date() == span.start.date()
    return f"{span.end:%H:%M}" if same_day else f"{short_day(span.end)} {span.end:%H:%M}"


def _gap_words(gap: Span, name_day: bool = False) -> str:
    day = f"{gap.start:%A} " if name_day else ""
    return f"{day}{gap.start:%H:%M} to {gap.end:%H:%M}"
