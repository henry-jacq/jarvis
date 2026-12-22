"""An event to add: checked, worded for the confirmation sheet, and in Google's format. Pure."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from typing import Annotated
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BeforeValidator, Field, JsonValue

from jarvis.engine.connectors.base import Args, ConnectorError, NeedsDetail, Preview
from jarvis.engine.connectors.google_calendar.dates import Span, full_day, length_words
from jarvis.kernel.events import PreviewField

MAX_MINUTES = 14 * 24 * 60


def _moment(value: object) -> date:
    """A date without a time stays a date, so a missing time is noticed and never becomes midnight."""
    if isinstance(value, date):  # a datetime is one too
        return value
    if not isinstance(value, str):
        raise ValueError("write it as YYYY-MM-DDTHH:MM")
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return datetime.fromisoformat(value.strip())


Moment = Annotated[datetime | date, BeforeValidator(_moment)]


class AddArgs(Args):
    title: str = Field(min_length=1, max_length=300)
    #: A date and time, or a date alone for an all-day event.
    start: Moment
    #: The same; for an all-day event, its last day.
    end: Moment | None = None
    minutes: int | None = Field(default=None, gt=0, le=MAX_MINUTES)
    all_day: bool = False
    place: str = Field(default="", max_length=500)
    #: An IANA name such as "Europe/London"; empty means the owner's own.
    time_zone: str = ""


# ── checking ─────────────────────────────────────────────────────────────

def exact_event(args: AddArgs, now: datetime, own_zone: str) -> AddArgs:
    """The same event with its start, end and time zone settled.

    Raises `NeedsDetail` for what is missing and `ConnectorError` for a start that has passed.
    """
    zone = _zone(args.time_zone, own_zone)
    if args.all_day:
        start, end = _all_day(args, now.astimezone(zone).date())
    else:
        start, end = _timed(args, zone, now)
    return args.model_copy(update={"start": start, "end": end, "minutes": None, "time_zone": zone.key})


def _zone(name: str, own_zone: str) -> ZoneInfo:
    if not name or name.upper() == "IST":  # the prompt calls the owner's zone IST, which isn't an IANA name
        return ZoneInfo(own_zone)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):  # OSError: a folder of zones, such as "Asia"
        raise NeedsDetail("the time zone") from None


def _timed(args: AddArgs, zone: ZoneInfo, now: datetime) -> tuple[datetime, datetime]:
    if not isinstance(args.start, datetime):
        raise NeedsDetail("a start time")
    start = _in_zone(args.start, zone)
    if start <= now:
        raise ConnectorError("that start has already passed.")
    end = _timed_end(args, start, zone)
    if Span(start, end).length <= timedelta(0):
        raise NeedsDetail("an end after the start")
    return start, end


def _timed_end(args: AddArgs, start: datetime, zone: ZoneInfo) -> datetime:
    if isinstance(args.end, datetime):
        return _in_zone(args.end, zone)
    if args.minutes is None:
        raise NeedsDetail("an end time or a length")
    return (start.astimezone(UTC) + timedelta(minutes=args.minutes)).astimezone(zone)


def _all_day(args: AddArgs, today: date) -> tuple[date, date]:
    first, last = _days(args)
    if first < today:
        raise ConnectorError("that day has already passed.")
    if last < first:
        raise NeedsDetail("a last day after the first")
    return first, last


def _in_zone(moment: datetime, zone: ZoneInfo) -> datetime:
    """A time without an offset is the time on the clock in `zone`."""
    return moment.astimezone(zone) if moment.tzinfo else moment.replace(tzinfo=zone)


def _days(event: AddArgs) -> tuple[date, date]:
    """The first and last day of an all-day event."""
    return _day(event.start), _day(event.end or event.start)


def _day(moment: date) -> date:
    return moment.date() if isinstance(moment, datetime) else moment


# ── an exact event, for the sheet and for Google ─────────────────────────

def _times(event: AddArgs) -> Span | None:
    """When an exact event starts and ends, or None if it lasts all day."""
    if isinstance(event.start, datetime) and isinstance(event.end, datetime):
        return Span(event.start, event.end)
    return None


def when_added(event: AddArgs) -> str:
    """ "Friday 25 December 2026 at 17:00", or the day or days of an all-day event """
    if times := _times(event):
        return f"{full_day(times.start)} at {times.start:%H:%M}"
    first, last = _days(event)
    return full_day(first) if first == last else f"{full_day(first)} to {full_day(last)}"


def preview(event: AddArgs, own_zone: str) -> Preview:
    """Everything that will be saved, in full."""
    times = _times(event)
    when = _all_day_fields(event) if times is None else _timed_fields(times, event.time_zone, own_zone)
    fields = {"Title": event.title, **when, "Place": event.place or "None given"}
    return Preview("Add this to your calendar?",
                   [PreviewField(label=label, value=value) for label, value in fields.items()])


def _all_day_fields(event: AddArgs) -> dict[str, str]:
    first, last = _days(event)
    count = (last - first).days + 1
    return {"Date": when_added(event), "Length": "All day" if count == 1 else f"{count} days, all day",
            "Shows as": "Free"}


def _timed_fields(times: Span, time_zone: str, own_zone: str) -> dict[str, str]:
    start, end = times.start, times.end
    end_day = "" if end.date() == start.date() else f"{full_day(end)}, "
    fields = {"Date": full_day(start), "Start": f"{start:%H:%M}",
              "End": f"{end_day}{end:%H:%M} ({length_words(times.length)})", "Time zone": time_zone}
    if time_zone != own_zone:
        own_start = start.astimezone(ZoneInfo(own_zone))
        fields["Start, your time"] = f"{full_day(own_start)}, {own_start:%H:%M}"
    return fields


def google_event(event: AddArgs) -> dict[str, JsonValue]:
    """The body of Google's insert request. It names no guests, so nobody is invited."""
    body: dict[str, JsonValue] = {"id": event_id(event), "summary": event.title, "location": event.place}
    if times := _times(event):
        return body | {"start": {"dateTime": times.start.isoformat(), "timeZone": event.time_zone},
                       "end": {"dateTime": times.end.isoformat(), "timeZone": event.time_zone}}
    first, last = _days(event)
    # Google's end date is the day after the last one. "transparent" is "Free", as in Google's own app.
    return body | {"start": {"date": first.isoformat()}, "end": {"date": (last + timedelta(days=1)).isoformat()},
                   "transparency": "transparent"}


def event_id(event: AddArgs) -> str:
    """An id made from the details, so Google refuses the same event a second time.

    Google allows 5 to 1024 of the characters 0-9 and a-v, which hexadecimal fits.
    """
    times = _times(event)
    moments = _days(event) if times is None else (times.start.astimezone(UTC), times.end.astimezone(UTC))
    details = [event.title, event.place, event.time_zone, *(moment.isoformat() for moment in moments)]
    return sha256("\n".join(details).encode()).hexdigest()
