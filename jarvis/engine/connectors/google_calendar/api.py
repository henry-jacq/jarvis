"""The two Google Calendar requests Jarvis makes: read the main calendar's events, and add one.

https://developers.google.com/workspace/calendar/api/v3/reference/events (read 2026-12-22)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import httpx
from pydantic import AwareDatetime, BaseModel, Field, JsonValue, ValidationError

from jarvis.engine.connectors.base import ConnectorContext, ConnectorError, OutcomeUnknown
from jarvis.engine.connectors.google_calendar.dates import Span
from jarvis.engine.connectors.google_sign_in import GoogleSignIn

API_HOST = "www.googleapis.com"
EVENTS_URL = f"https://{API_HOST}/calendar/v3/calendars/primary/events"
#: Only what Jarvis shows. Descriptions and guests' addresses are never fetched.
FIELDS = "nextPageToken,items(id,status,summary,location,start,end,transparency,attendees(self,responseStatus))"
PAGE_SIZE = 250
MAX_PAGES = 10

UNREADABLE = "Google sent an answer I couldn't read."
CHECK_FIRST = "please check the calendar before adding it again."
BUSY = "Google is limiting requests at the moment. Try again in a minute."
#: What to tell the owner, by the reason Google gives.
REASONS = {
    "rateLimitExceeded": BUSY,
    "userRateLimitExceeded": BUSY,
    "quotaExceeded": BUSY,
    "accessNotConfigured": "the Google Calendar API is off. Turn it on in your Google Cloud project.",
    "insufficientPermissions": "a permission is missing. Disconnect Calendar, then connect it again.",
}


@dataclass(frozen=True)
class Event:
    id: str
    title: str
    #: In the owner's time zone; an all-day event runs from midnight to midnight.
    span: Span
    all_day: bool
    #: It blocks the time: Google's "Busy", and not an invitation the owner declined.
    busy: bool
    declined: bool
    place: str


# ── Google's format ──────────────────────────────────────────────────────

class _When(BaseModel):
    day: date | None = Field(default=None, alias="date")
    moment: AwareDatetime | None = Field(default=None, alias="dateTime")

    def in_zone(self, zone: ZoneInfo) -> datetime:
        if self.moment is not None:
            return self.moment.astimezone(zone)
        if self.day is not None:
            return datetime.combine(self.day, time(), zone)
        raise ConnectorError(UNREADABLE)


class _Attendee(BaseModel):
    is_owner: bool = Field(default=False, alias="self")
    response: str = Field(default="", alias="responseStatus")


class _Item(BaseModel):
    id: str
    status: str = ""
    summary: str = ""
    location: str = ""
    #: A cancelled event may have neither.
    start: _When = _When()
    end: _When = _When()
    transparency: str = "opaque"
    attendees: list[_Attendee] = []

    def event(self, zone: ZoneInfo) -> Event:
        declined = any(person.is_owner and person.response == "declined" for person in self.attendees)
        return Event(id=self.id, title=" ".join(self.summary.split()) or "(no title)",
                     span=Span(self.start.in_zone(zone), self.end.in_zone(zone)), all_day=self.start.moment is None,
                     busy=self.transparency != "transparent" and not declined, declined=declined,
                     place=" ".join(self.location.split()))


class _Page(BaseModel):
    items: list[_Item] = []
    next_page: str = Field(default="", alias="nextPageToken")


class _Reason(BaseModel):
    reason: str = ""


class _Problem(BaseModel):
    errors: list[_Reason] = []


class _Failure(BaseModel):
    error: _Problem


# ── the requests ─────────────────────────────────────────────────────────

class CalendarApi:
    def __init__(self, ctx: ConnectorContext, sign_in: GoogleSignIn) -> None:
        self._ctx = ctx
        self._sign_in = sign_in

    def events(self, span: Span, zone: ZoneInfo) -> list[Event]:
        """Every event that touches `span`, in order of start. Repeating events come one by one."""
        found: list[Event] = []
        page_token = ""
        for _ in range(MAX_PAGES):
            page = self._page(span, page_token)
            found += [item.event(zone) for item in page.items if item.status != "cancelled"]
            page_token = page.next_page
            if not page_token:
                return sorted((event for event in found if _touches(event.span, span)),
                              key=lambda event: event.span.start)
        raise ConnectorError("there is too much on the calendar then. Ask for fewer days.")

    def _page(self, span: Span, page_token: str) -> _Page:
        params = {"timeMin": span.start.isoformat(timespec="seconds"),
                  "timeMax": span.end.isoformat(timespec="seconds"), "singleEvents": "true", "orderBy": "startTime",
                  "maxResults": str(PAGE_SIZE), "maxAttendees": "1", "fields": FIELDS}
        if page_token:
            params["pageToken"] = page_token
        response = self._get(params)
        if response.status_code == 401:  # expired early, or the sign-in is gone: a new token settles which
            self._sign_in.discard_access_token()
            response = self._get(params)
        _check(response)
        try:
            return _Page.model_validate_json(response.content)
        except ValidationError:
            raise ConnectorError(UNREADABLE) from None  # its text would quote the calendar

    def _get(self, params: dict[str, str]) -> httpx.Response:
        headers = self._headers()
        with self._ctx.http() as http:
            return http.get(EVENTS_URL, params=params, headers=headers)

    def insert(self, event: dict[str, JsonValue]) -> None:
        """Add an event, once. `OutcomeUnknown` means Google may have it."""
        headers = self._headers()
        try:
            with self._ctx.http() as http:
                response = http.post(EVENTS_URL, params={"sendUpdates": "none"}, headers=headers, json=event)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise  # it never left this PC
        except httpx.HTTPError:
            raise OutcomeUnknown(CHECK_FIRST) from None
        if response.status_code >= 500:
            raise OutcomeUnknown(CHECK_FIRST)
        if response.status_code == 409:
            raise ConnectorError("that exact event was added before. If you deleted it, restore it from Google's bin.")
        if response.status_code == 401:
            self._sign_in.discard_access_token()
            self._sign_in.access_token()  # raises NeedsSignIn if the sign-in is gone
            raise ConnectorError("Google didn't accept the sign-in, so nothing was added. Please ask again.")
        _check(response)

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._sign_in.access_token()}"}


def _touches(event: Span, span: Span) -> bool:
    """Google filters by the calendar's own time zone, which can let in a neighbouring all-day event."""
    return event.start < span.end and (event.end > span.start or event.start == span.start)


def _check(response: httpx.Response) -> None:
    """Raise `ConnectorError` unless the request worked."""
    if response.is_success:
        return
    if response.status_code == 429:
        raise ConnectorError(BUSY)
    if response.status_code >= 500:
        raise ConnectorError("Google Calendar isn't answering properly. Try again in a minute.")
    raise ConnectorError(REASONS.get(_reason(response), "Google Calendar refused the request."))


def _reason(response: httpx.Response) -> str:
    try:
        errors = _Failure.model_validate_json(response.content).error.errors
    except ValidationError:
        return ""
    return errors[0].reason if errors else ""
