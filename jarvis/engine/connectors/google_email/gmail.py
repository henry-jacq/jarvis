"""The few Gmail REST calls the Email connector needs, and the shape of their answers.

Reading asks only for what is shown: headers for a list, the text for one message. It never
downloads an attachment and never changes a message, so nothing is marked as read.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from datetime import datetime

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic.alias_generators import to_camel

from jarvis.engine.connectors.base import ConnectorError, NeedsSignIn, OutcomeUnknown

HOST = "gmail.googleapis.com"
#: The narrowest scopes that read and send. `gmail.metadata` can't search or open a message.
SCOPES = (
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
)

_BASE = f"https://{HOST}/gmail/v1/users/me"
_LISTED_HEADERS = ("From", "To", "Cc", "Reply-To", "Subject", "Message-ID", "References")
_CHECK_SENT = "check your Sent folder before trying again."


class _Answer(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class Header(_Answer):
    name: str
    value: str = ""


class PartBody(_Answer):
    #: base64url text; empty when the content must be fetched separately as an attachment.
    data: str = ""
    attachment_id: str = ""


class Part(_Answer):
    mime_type: str = ""
    filename: str = ""
    headers: tuple[Header, ...] = ()
    body: PartBody = PartBody()
    parts: tuple[Part, ...] = ()


class Message(_Answer):
    id: str
    thread_id: str
    snippet: str = ""
    internal_date: datetime | None = None
    payload: Part = Part()

    def header(self, name: str) -> str:
        """The first header with this name, or "". Its text is untrusted and may still be encoded."""
        for header in self.payload.headers:
            if header.name.lower() == name.lower():
                return header.value
        return ""


class _Ref(_Answer):
    id: str


class _Page(_Answer):
    messages: tuple[_Ref, ...] = ()
    next_page_token: str = ""


class _Profile(_Answer):
    email_address: str


class Gmail:
    def __init__(self, http: httpx.Client, token: str) -> None:
        self._http = http
        self._headers = {"Authorization": f"Bearer {token}"}

    def address(self) -> str:
        """The signed-in account's own address."""
        return self._get("profile", {}, _Profile).email_address

    def find(self, limit: int, query: str = "", labels: Sequence[str] = ()) -> tuple[list[str], bool]:
        """Up to `limit` message ids, newest first, and whether there are more."""
        ids: list[str] = []
        page_token = ""
        while True:
            params: dict[str, str | int | Sequence[str]] = {"maxResults": limit - len(ids)}
            if query:
                params["q"] = query
            if labels:
                params["labelIds"] = labels
            if page_token:
                params["pageToken"] = page_token
            page = self._get("messages", params, _Page)
            ids += [ref.id for ref in page.messages]
            page_token = page.next_page_token
            # Gmail may send a short page with more to come, but an empty one ends the search.
            if len(ids) >= limit or not page_token or not page.messages:
                return ids[:limit], bool(page_token)

    def headers(self, message_id: str) -> Message:
        """A message's headers and snippet, without its body."""
        return self._get(f"messages/{message_id}",
                         {"format": "metadata", "metadataHeaders": _LISTED_HEADERS}, Message)

    def message(self, message_id: str) -> Message:
        return self._get(f"messages/{message_id}", {"format": "full"}, Message)

    def send(self, mail: bytes, thread_id: str = "") -> None:
        """Send one finished message with exactly one request. It is never repeated.

        A clear refusal means nothing was sent. Anything else that isn't a success leaves
        the outcome open, because Gmail may have taken the message before the answer was lost.
        """
        payload = {"raw": base64.urlsafe_b64encode(mail).decode("ascii")}
        if thread_id:
            payload["threadId"] = thread_id
        try:
            response = self._http.post(f"{_BASE}/messages/send", json=payload, headers=self._headers)
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise ConnectorError("I couldn't reach Gmail, so nothing was sent.") from None
        except httpx.HTTPError:
            raise OutcomeUnknown(_CHECK_SENT) from None
        if response.is_success:
            return
        if response.is_client_error and response.status_code != httpx.codes.REQUEST_TIMEOUT:
            raise _refusal(response, "Nothing was sent. ")
        raise OutcomeUnknown(_CHECK_SENT)

    def _get[AnswerT: _Answer](self, path: str, params: dict[str, str | int | Sequence[str]],
                               answer: type[AnswerT]) -> AnswerT:
        response = self._http.get(f"{_BASE}/{path}", params=params, headers=self._headers)
        if not response.is_success:
            raise _refusal(response)
        try:
            return answer.model_validate_json(response.content)
        except ValidationError:  # its message would quote the mail
            raise ConnectorError("Gmail sent an answer I can't read.") from None


def _refusal(response: httpx.Response, prefix: str = "") -> ConnectorError:
    """What to tell the owner about an error status. Google's own message is left out."""
    status = response.status_code
    if status == httpx.codes.UNAUTHORIZED:
        return NeedsSignIn(f"{prefix}Gmail needs you to sign in again.")
    # Gmail answers 403 for its rate limits too; the reason in the body tells them apart.
    if status == httpx.codes.TOO_MANY_REQUESTS or (
        status == httpx.codes.FORBIDDEN and "LimitExceeded" in response.text
    ):
        return ConnectorError(f"{prefix}Gmail is limiting requests; try again in a few minutes.")
    if status == httpx.codes.FORBIDDEN:
        return ConnectorError(f"{prefix}Gmail refused. Check that the Gmail API is on in your Google "
                              "project, then disconnect and connect Email again.")
    if status == httpx.codes.NOT_FOUND:
        return ConnectorError(f"{prefix}Gmail can't find that message any more.")
    return ConnectorError(f"{prefix}Gmail answered with an error ({status}); try again later.")
