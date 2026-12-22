"""A pretend Gmail for tests: invented mail, a few search operators, paging and faults."""

from __future__ import annotations

import base64
import email
import email.policy
import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from email.message import EmailMessage

import httpx
import pytest

from jarvis.engine.connectors import google_email, runtime
from jarvis.engine.connectors.base import ConnectorContext, NeedsSignIn, Status
from jarvis.kernel.events import ConnectorState

ME = "owner@example.com"
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)

_TERM = re.compile(r'(-?)(from|to|cc|subject):(?:\(([^)]*)\)|"([^"]*)"|(\S+))')


def encoded(text: str, charset: str = "utf-8") -> str:
    return base64.urlsafe_b64encode(text.encode(charset)).decode("ascii").rstrip("=")


def part(mime_type: str, text: str = "", *, charset: str = "utf-8", label: str | None = None,
         filename: str = "", parts: tuple[dict, ...] = (), attachment_id: str = "") -> dict:
    """One MIME part as Gmail sends it. `label` is the charset it claims, right or wrong."""
    body = {"attachmentId": attachment_id} if attachment_id else {"data": encoded(text, charset)}
    return {"mimeType": mime_type, "filename": filename, "parts": list(parts), "body": body,
            "headers": [{"name": "Content-Type", "value": f'{mime_type}; charset="{label or charset}"'}]}


class FakeGmail:
    """Answers requests like Gmail's REST API. Install it with the `gmail` fixture."""

    def __init__(self) -> None:
        self.mail: list[dict] = []  # newest first
        self.requests: list[httpx.Request] = []
        self.page_size = 500
        #: Called before each request is answered: return a response or raise to break it.
        self.fault: Callable[[httpx.Request], httpx.Response | None] = lambda request: None

    def add(self, mail_id: str, sender: str, subject: str = "Hello", body: str = "Hi.", *,
            payload: dict | None = None, to: str = ME, labels: tuple[str, ...] = ("INBOX",), snippet: str = "",
            **headers: str) -> None:
        """Add an older message. Extra headers use underscores: `reply_to="..."`."""
        named = {"From": sender, "To": to, "Subject": subject, "Message-ID": f"<{mail_id}@example.com>",
                 **{name.replace("_", "-").title().replace("-Id", "-ID"): value for name, value in headers.items()}}
        content = payload or part("text/plain", body)
        self.mail.append({
            "id": mail_id, "threadId": f"thread-{mail_id}", "labelIds": list(labels), "snippet": snippet,
            "internalDate": str(int(NOW.timestamp() * 1000) - 60_000 * len(self.mail)),
            "payload": {**content, "headers": [*({"name": n, "value": v} for n, v in named.items()),
                                               *content["headers"]]},
        })

    # ── what a test looks at ─────────────────────────────────────────────

    @property
    def posts(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests if request.method == "POST"]

    @property
    def sent(self) -> list[EmailMessage]:
        """Every message Gmail was asked to send, parsed."""
        return [email.message_from_bytes(raw, policy=email.policy.default) for raw in self.sent_bytes]

    @property
    def sent_bytes(self) -> list[bytes]:
        return [base64.urlsafe_b64decode(post["raw"]) for post in self.posts]

    # ── the API ──────────────────────────────────────────────────────────

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == "Bearer test-access"
        broken = self.fault(request)
        if broken is not None:
            return broken
        name = request.url.path.removeprefix("/gmail/v1/users/me/")
        if request.method == "POST":
            assert name == "messages/send"
            return httpx.Response(200, json={"id": "sent-1", "threadId": "t", "labelIds": ["SENT"]})
        if name == "profile":
            return httpx.Response(200, json={"emailAddress": ME, "messagesTotal": len(self.mail)})
        if name == "messages":
            return self._list(request.url.params)
        return self._get(name.removeprefix("messages/"), request.url.params)

    def _list(self, params: httpx.QueryParams) -> httpx.Response:
        labels = set(params.get_list("labelIds"))
        found = [m for m in self.mail if labels <= set(m["labelIds"]) and self._matches(m, params.get("q", ""))]
        start = int(params.get("pageToken", 0))
        end = start + min(int(params["maxResults"]), self.page_size)
        page: dict[str, object] = {"resultSizeEstimate": len(found)}
        if found[start:end]:
            page["messages"] = [{"id": m["id"], "threadId": m["threadId"]} for m in found[start:end]]
        if end < len(found):
            page["nextPageToken"] = str(end)
        return httpx.Response(200, json=page)

    def _get(self, message_id: str, params: httpx.QueryParams) -> httpx.Response:
        for message in self.mail:
            if message["id"] == message_id:
                if params["format"] == "full":
                    return httpx.Response(200, json=message)
                wanted = {name.lower() for name in params.get_list("metadataHeaders")}
                headers = [h for h in message["payload"]["headers"] if h["name"].lower() in wanted]
                return httpx.Response(200, json={**message, "payload": {"mimeType": "x", "headers": headers}})
        return httpx.Response(404, json={"error": {"code": 404}})

    @staticmethod
    def _matches(message: dict, query: str) -> bool:
        headers = {h["name"].lower(): h["value"].lower() for h in message["payload"]["headers"]}

        def has(term: re.Match[str]) -> bool:
            words = next(group for group in term.groups()[2:] if group is not None).lower().split()
            return all(word in headers.get(term[2], "") for word in words)

        choices = re.search(r"\{(.*?)\}", query)
        if choices and not any(has(term) for term in _TERM.finditer(choices[1])):
            return False
        rest = re.sub(r"\{.*?\}", "", query)
        return all(has(term) != bool(term[1]) for term in _TERM.finditer(rest))


class FakeSignIn:
    """Stands in for `GoogleSignIn`: always signed in unless a test says otherwise."""

    error: Exception | None = None
    #: The sign-in is gone at Google, which shows once the current token is discarded.
    revoked = False
    discarded = 0

    def __init__(self, connector_id: str, scopes: tuple[str, ...], ctx: ConnectorContext) -> None:
        assert connector_id == "email" and scopes

    def status(self) -> Status:
        return Status(ConnectorState.CONNECTED)

    def start(self) -> str:
        return "https://accounts.google.com/sign-in"

    def access_token(self) -> str:
        if self.error is not None:
            raise self.error
        return "test-access"

    def discard_access_token(self) -> None:
        FakeSignIn.discarded += 1
        if self.revoked:
            FakeSignIn.error = NeedsSignIn("Google no longer accepts this sign-in.")

    def disconnect(self) -> None:
        pass


def install(monkeypatch: pytest.MonkeyPatch) -> FakeGmail:
    """Put a fake Gmail and a fake sign-in behind the Email connector for one test."""
    fake = FakeGmail()
    for name, value in {"error": None, "revoked": False, "discarded": 0}.items():
        monkeypatch.setattr(FakeSignIn, name, value)
    monkeypatch.setattr(google_email, "GoogleSignIn", FakeSignIn)
    monkeypatch.setattr(runtime, "current", replace(
        runtime.current, open_link=lambda url: pytest.fail(f"opened {url}"),
        transport=lambda: httpx.MockTransport(fake), now=lambda: NOW))
    return fake
