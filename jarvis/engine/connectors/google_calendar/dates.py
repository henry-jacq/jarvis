"""Days, spans and lengths, and how Jarvis words them. Pure."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class Span:
    """From `start` up to, not including, `end`."""

    start: datetime
    end: datetime

    @property
    def length(self) -> timedelta:
        """The real time that passes, whatever clock change falls inside."""
        return self.end.astimezone(UTC) - self.start.astimezone(UTC)


def whole_days(first: date, last: date, zone: ZoneInfo) -> Span:
    """From midnight on `first` to the midnight that ends `last`."""
    return Span(datetime.combine(first, time(), zone), datetime.combine(last + timedelta(days=1), time(), zone))


def full_day(day: date) -> str:
    """ "Friday 25 December 2026" """
    return f"{day:%A} {day.day} {day:%B} {day.year}"


def short_day(day: date) -> str:
    """ "Fri 25 Dec" """
    return f"{day:%a} {day.day} {day:%b}"


def when_words(first: date, last: date, today: date) -> str:
    """ "today", "on Friday 25 December" or "from Friday 25 December to Sunday 27 December" """
    if first != last:
        return f"from {first:%A} {first.day} {first:%B} to {last:%A} {last.day} {last:%B}"
    near = {-1: "yesterday", 0: "today", 1: "tomorrow"}
    return near.get((first - today).days, f"on {first:%A} {first.day} {first:%B}")


def length_words(length: timedelta) -> str:
    """ "45 min", "1 h" or "1 h 30 min" """
    hours, minutes = divmod(round(length.total_seconds() / 60), 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes} min" if minutes else f"{hours} h"
