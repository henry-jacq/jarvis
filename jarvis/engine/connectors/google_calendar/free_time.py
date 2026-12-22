"""Finding free time: busy spans in, gaps out. Pure."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from jarvis.engine.connectors.google_calendar.dates import Span


def daily_windows(first: date, last: date, after: time, before: time, zone: ZoneInfo, now: datetime) -> list[Span]:
    """The hours to look in, one span a day, leaving out what has already passed."""
    windows = []
    for offset in range((last - first).days + 1):
        day = first + timedelta(days=offset)
        start = max(datetime.combine(day, after, zone), now.astimezone(zone))
        end = datetime.combine(day, before, zone)
        if start < end:
            windows.append(Span(start, end))
    return windows


def gaps(busy: Iterable[Span], window: Span, shortest: timedelta) -> list[Span]:
    """The free spans in `window` that last at least `shortest`."""
    free = []
    free_from = window.start
    for taken in sorted(busy, key=lambda span: span.start):
        free.append(Span(free_from, min(taken.start, window.end)))
        free_from = max(free_from, taken.end)
    free.append(Span(free_from, window.end))
    return [gap for gap in free if gap.length >= shortest]
