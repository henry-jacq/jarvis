"""Standard five-field cron expressions, evaluated in a schedule's own timezone.

Fields: minute (0-59), hour (0-23), day of month (1-31), month (1-12 or jan-dec) and
day of week (0-7 or sun-sat; 0 and 7 are Sunday). Each field takes `*`, a number, a
range `a-b`, a step `*/n` or `a-b/n`, or a comma-separated list of those.
As in Vixie cron, when both day of month and day of week are restricted, a day matches
if either does.

No dependency: a few dozen lines are easier to audit than a third-party package.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_MONTHS = {name: i for i, name in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DAYS = {name: i for i, name in enumerate(["sun", "mon", "tue", "wed", "thu", "fri", "sat"])}
#: How far ahead to look for the next match (covers 29 February and similar rare dates).
_SEARCH_DAYS = 366 * 8


class CronError(ValueError):
    """An expression that isn't a valid five-field cron expression."""


@dataclass(frozen=True)
class Cron:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 = Sunday
    days_restricted: bool
    weekdays_restricted: bool

    def matches_day(self, day: date) -> bool:
        if day.month not in self.months:
            return False
        dom = day.day in self.days
        dow = (day.isoweekday() % 7) in self.weekdays
        if self.days_restricted and self.weekdays_restricted:
            return dom or dow
        return dom and dow


def _parse_field(text: str, low: int, high: int, names: dict[str, int] | None = None) -> tuple[frozenset[int], bool]:
    def value(token: str) -> int:
        token = token.strip().lower()
        if names and token in names:
            return names[token]
        if not token.isdigit():
            raise CronError(f"bad value {token!r}")
        return int(token)

    out: set[int] = set()
    # Vixie cron: a field that starts with "*" (including "*/n") counts as unrestricted.
    restricted = not text.startswith("*")
    for part in text.split(","):
        base, _, step_text = part.partition("/")
        step = value(step_text) if step_text else 1
        if step < 1:
            raise CronError("step must be at least 1")
        if base == "*":
            start, end = low, high
        elif "-" in base:
            a, b = base.split("-", 1)
            start, end = value(a), value(b)
        else:
            start = value(base)
            end = high if step_text else start
        if not (low <= start <= high and low <= end <= high) or start > end:
            raise CronError(f"{part!r} is outside {low}-{high}")
        out.update(range(start, end + 1, step))
    return frozenset(out), restricted


def parse(expression: str) -> Cron:
    fields = expression.split()
    if len(fields) != 5:
        raise CronError(f"expected 5 fields, got {len(fields)}: {expression!r}")
    minutes, _ = _parse_field(fields[0], 0, 59)
    hours, _ = _parse_field(fields[1], 0, 23)
    days, days_restricted = _parse_field(fields[2], 1, 31)
    months, _ = _parse_field(fields[3], 1, 12, _MONTHS)
    weekdays, weekdays_restricted = _parse_field(fields[4], 0, 7, _DAYS)
    weekdays = frozenset(d % 7 for d in weekdays)
    return Cron(minutes, hours, days, months, weekdays, days_restricted, weekdays_restricted)


def zone(name: str | None) -> ZoneInfo | timezone:
    if not name:
        return timezone.utc
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise CronError(f"unknown timezone {name!r}") from exc


def next_after(expression: str, after: datetime, tz: str | None = "UTC") -> datetime:
    """The first matching minute strictly after `after`, as an aware UTC datetime.

    Local times that don't exist (skipped by a DST change) are not matched; ambiguous ones
    match their first occurrence. India has no DST, so Asia/Kolkata is unaffected.
    """
    cron = parse(expression)
    zone_info = zone(tz)
    if after.tzinfo is None:
        after = after.replace(tzinfo=timezone.utc)
    local = after.astimezone(zone_info).replace(second=0, microsecond=0) + timedelta(minutes=1)
    day = local.date()
    for offset in range(_SEARCH_DAYS):
        current = day + timedelta(days=offset)
        if not cron.matches_day(current):
            continue
        for hour in sorted(cron.hours):
            for minute in sorted(cron.minutes):
                candidate = datetime(current.year, current.month, current.day, hour, minute, tzinfo=zone_info)
                if candidate < local:
                    continue
                as_utc = candidate.astimezone(timezone.utc)
                if as_utc.astimezone(zone_info).replace(tzinfo=None) != candidate.replace(tzinfo=None):
                    continue  # a nonexistent local time (DST gap)
                return as_utc
    raise CronError(f"{expression!r} never matches")


def next_run(expression: str, base_time: datetime, tz: str | None = "UTC") -> datetime:
    """The next run of a schedule expression after `base_time`.

    `interval:<seconds>` counts from `base_time`; `cron:<five fields>` is evaluated in `tz`.
    Raises CronError (a ValueError) for an expression the scheduler can't run.
    """
    if base_time.tzinfo is None:
        base_time = base_time.replace(tzinfo=timezone.utc)
    kind, _, body = expression.strip().partition(":")
    kind = kind.lower()
    if kind == "interval":
        if not body.strip().isdigit() or int(body) < 1:
            raise CronError("interval must be a whole number of seconds, at least 1")
        return base_time + timedelta(seconds=int(body))
    if kind == "cron":
        return next_after(body, base_time, tz)
    raise CronError(f"unknown schedule expression {expression!r}; use interval:<seconds> or cron:<5 fields>")
