"""Routine timings in words to the scheduler's expressions ("cron:M H * * D" or "interval:SECONDS").

Times are wall-clock times in the assistant's timezone (Asia/Kolkata); the schedule row
stores that timezone. Supported: "every weekday at 9", "daily at 18:30", "every day at 6pm",
"every monday and thursday at 7:15", "weekends at 10am", "every morning", "hourly",
"every 2 hours", "every 15 minutes".
"""

from __future__ import annotations

import re

TIMEZONE = "Asia/Kolkata"

_DAYS = {
    "sunday": 0, "sun": 0, "monday": 1, "mon": 1, "tuesday": 2, "tue": 2, "tues": 2,
    "wednesday": 3, "wed": 3, "thursday": 4, "thu": 4, "thurs": 4, "friday": 5, "fri": 5,
    "saturday": 6, "sat": 6,
}
_PARTS_OF_DAY = {"morning": (9, 0), "noon": (12, 0), "midday": (12, 0), "afternoon": (14, 0),
                 "evening": (18, 0), "night": (21, 0), "midnight": (0, 0)}
_UNITS = {"minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400}

_TIME = re.compile(r"\b(?:at\s+)?(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?(?=\s|$|,)")
_INTERVAL = re.compile(r"\bevery\s+(\d+)\s*(minute|min|hour|hr|day)s?\b")


def _time_of_day(text: str) -> tuple[int, int] | None:
    for match in _TIME.finditer(text):
        hour, minute, meridiem = int(match.group(1)), int(match.group(2) or 0), (match.group(3) or "").replace(".", "")
        if "at" not in match.group(0) and not match.group(2) and not meridiem:
            continue  # a bare number ("every 2 days") is not a time
        if meridiem == "pm" and hour < 12:
            hour += 12
        elif meridiem == "am" and hour == 12:
            hour = 0
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour, minute
    for word, value in _PARTS_OF_DAY.items():
        if re.search(rf"\b{word}\b", text):
            return value
    return None


def _days(text: str) -> str | None:
    if re.search(r"\bweekdays?\b|\bworking days?\b|\bmonday to friday\b", text):
        return "1-5"
    if re.search(r"\bweekends?\b", text):
        return "0,6"
    found = sorted({n for word, n in _DAYS.items() if re.search(rf"\b{word}s?\b", text)})
    return ",".join(str(n) for n in found) if found else None


def to_schedule_expression(when: str) -> str | None:
    """The scheduler expression for `when`, or None if it isn't understood."""
    text = " ".join(when.lower().replace(",", " , ").split())
    match = _INTERVAL.search(text)
    if match and not _time_of_day(text):
        return f"interval:{int(match.group(1)) * _UNITS[match.group(2)]}"
    if re.search(r"\bhourly\b|\bevery hour\b", text):
        return "interval:3600"
    if re.search(r"\bevery (minute|min)\b", text):
        return "interval:60"
    days = _days(text)
    time = _time_of_day(text)
    daily = re.search(r"\b(daily|every day|each day|everyday|every (morning|evening|night|afternoon))\b", text)
    if days is None and not daily and time is None:
        return None
    hour, minute = time or (9, 0)
    return f"cron:{minute} {hour} * * {days or '*'}"
