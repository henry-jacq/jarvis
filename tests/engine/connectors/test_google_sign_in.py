"""Google sign-in: the whole trip through the browser, refreshing, and leaving nothing behind."""

from __future__ import annotations

import logging
import socket
import threading
from base64 import urlsafe_b64encode
from dataclasses import replace
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
import pytest

from jarvis.engine.connectors import google_sign_in, loopback, registry, runtime
from jarvis.engine.connectors.base import (
    ActionSpec,
    Connector,
    ConnectorContext,
    ConnectorError,
    Manifest,
    NeedsSignIn,
    Status,
)
from jarvis.engine.connectors.google_sign_in import CLIENT_ID, CLIENT_SECRET, SIGN_IN_HOST, TOKEN_HOST, GoogleSignIn
from jarvis.engine.connectors.loopback import Answer, read_answer
from jarvis.engine.connectors.mock import NoArgs
from jarvis.engine.facade import Jarvis
from jarvis.engine.models.security import AuditEvent
from jarvis.kernel.events import ConnectorState, ConnectorStatus
from jarvis.kernel.net import RequestLog, guarded_client
from jarvis.kernel.secrets import delete_secret, get_secret, set_secret
from tests.engine.connectors.google import (
    ACCESS,
    CLIENT,
    CODE,
    REFRESH,
    SECRET,
    Clock,
    FakeGoogle,
    answer,
    page_query,
    refused,
    settle,
    signed_out,
    tokens,
)

ID = "agenda"
TOKEN = "GOOGLE_AGENDA_TOKEN"
READ, WRITE = "https://example.com/auth/read", "https://example.com/auth/write"
SCOPES = (READ, WRITE)
GRANTED = f"{READ} {WRITE}"


class Desk:
    """One owner at one PC: the sign-in under test and everything it can touch."""

    def __init__(self) -> None:
        self.google = FakeGoogle()
        self.clock = Clock()
        self.contacted: list[RequestLog] = []
        self.shown: list[Status] = []

    def context(self) -> ConnectorContext:
        return ConnectorContext(
            http=lambda: guarded_client((TOKEN_HOST,), self.contacted.append, self.google.transport()),
            open_link=lambda url: None, now=self.clock,
            status_changed=lambda: self.shown.append(self.sign_in().status()))

    def sign_in(self) -> GoogleSignIn:
        """A fresh object each time, as the service builds one per call."""
        return GoogleSignIn(ID, SCOPES, self.context())

    def signed_in(self) -> GoogleSignIn:
        set_secret(TOKEN, REFRESH)
        return self.sign_in()

    @property
    def status(self) -> Status:
        return self.sign_in().status()


@pytest.fixture
def desk(monkeypatch):
    with signed_out(monkeypatch):
        yield Desk()


# ── the trip through the browser ─────────────────────────────────────────

def test_the_page_asks_for_exactly_what_is_needed(desk) -> None:
    page = desk.sign_in().start()
    url, asked = urlsplit(page), page_query(page)
    assert (url.scheme, url.netloc, url.path) == ("https", SIGN_IN_HOST, "/o/oauth2/v2/auth")
    assert asked["redirect_uri"].startswith("http://127.0.0.1:")
    assert (asked["client_id"], asked["response_type"], asked["scope"]) == (CLIENT, "code", GRANTED)
    assert asked["code_challenge_method"] == "S256" and len(asked["state"]) >= 43
    assert SECRET not in page
    assert desk.shown == [Status(ConnectorState.DISCONNECTED, "Waiting for you to sign in, in the browser.")]


def test_a_complete_sign_in(desk) -> None:
    desk.google.replies = [tokens(GRANTED)]
    page = desk.sign_in().start()
    shown = answer(page, code=CODE)
    settle(ID)
    assert shown.status == 200 and "close this tab" in shown.text and CODE not in shown.text

    sent, asked = desk.google.form(), page_query(page)
    verifier = sent.pop("code_verifier")
    assert 43 <= len(verifier) <= 128
    assert urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=") == asked["code_challenge"]
    assert sent == {"client_id": CLIENT, "client_secret": SECRET, "code": CODE, "grant_type": "authorization_code",
                    "redirect_uri": asked["redirect_uri"]}

    assert get_secret(TOKEN) == REFRESH and desk.shown[-1] == Status(ConnectorState.CONNECTED)
    assert desk.sign_in().access_token() == ACCESS and len(desk.google.requests) == 1
    with pytest.raises(ConnectionRefusedError):
        answer(page, code=CODE)  # the address is gone


def test_a_declined_sign_in(desk) -> None:
    answer(desk.sign_in().start(), error="access_denied")
    settle(ID)
    assert "declined" in desk.status.detail and desk.shown[-1] == desk.status
    assert desk.google.requests == [] and get_secret(TOKEN) is None


def test_other_requests_are_ignored_while_waiting(desk) -> None:
    page = desk.sign_in().start()
    ignored = [answer(page, state="someone-elses", code=CODE), answer(page, path="/favicon.ico", code=CODE),
               answer(page), answer(page, method="POST", code=CODE)]
    assert [shown.status for shown in ignored] == [404, 404, 404, 501]
    assert desk.google.requests == [] and "Waiting" in desk.status.detail
    desk.google.replies = [tokens(GRANTED)]
    answer(page, code=CODE)
    settle(ID)
    assert desk.status.state is ConnectorState.CONNECTED


def test_a_silent_connection_does_not_block_the_answer(desk, monkeypatch) -> None:
    monkeypatch.setattr(loopback._Handler, "timeout", 0.05)
    desk.google.replies = [tokens(GRANTED)]
    page = desk.sign_in().start()
    address = urlsplit(page_query(page)["redirect_uri"])
    with socket.create_connection((address.hostname, address.port), timeout=10):  # browsers open spare ones
        assert answer(page, code=CODE).status == 200
    settle(ID)
    assert desk.status.state is ConnectorState.CONNECTED


@pytest.mark.parametrize("target", ["/", "/?code=c", "/?state=s", "/?state=S&code=c", "/other?state=s&code=c",
                                    "/?state=%F0%9F%98%80&code=c", "*", ""])
def test_an_answer_needs_the_right_path_and_state(target) -> None:
    assert read_answer(target, "s") is None
    assert read_answer("/?state=s&code=c&scope=x", "s") == Answer(code="c")


def test_an_unanswered_page_times_out(desk) -> None:
    page = desk.sign_in().start()
    desk.clock.advance(minutes=4, seconds=59)
    assert answer(page).status == 404  # still listening
    desk.clock.advance(seconds=1)
    settle(ID)
    assert "too long" in desk.status.detail and desk.google.requests == []


def test_an_unticked_permission_is_not_a_sign_in(desk) -> None:
    desk.google.replies = [tokens(READ)]
    answer(desk.sign_in().start(), code=CODE)
    settle(ID)
    assert "tick every box" in desk.status.detail and get_secret(TOKEN) is None
    assert len(desk.google.requests) == 1  # not revoked: that would end the other connectors' sign-ins
    with pytest.raises(NeedsSignIn):
        desk.sign_in().access_token()


def test_a_second_attempt_replaces_the_first(desk) -> None:
    first, second = desk.sign_in().start(), desk.sign_in().start()
    assert page_query(first)["state"] != page_query(second)["state"]
    try:
        answer(first, code="first-code")
    except OSError:
        pass  # its address may already be closed
    desk.google.replies = [tokens(GRANTED)]
    answer(second, code=CODE)
    settle(ID)
    assert [request.url.path for request in desk.google.requests] == ["/token"]
    assert desk.google.form()["code"] == CODE and desk.status.state is ConnectorState.CONNECTED


def test_disconnecting_stops_a_sign_in_that_is_waiting(desk) -> None:
    desk.sign_in().start()
    desk.sign_in().disconnect()
    settle(ID)
    assert desk.status == Status(ConnectorState.DISCONNECTED) and desk.google.requests == []


@pytest.mark.parametrize(("reply", "phrase"), [
    (httpx.ReadTimeout("slow"), "couldn't reach Google"),
    (refused("invalid_grant"), "connect again"),
    (refused("invalid_client", 401), CLIENT_SECRET),
    (httpx.Response(503, text="<html>busy</html>"), "Try again"),
    (httpx.Response(200, text="not json"), "couldn't read"),
    (tokens(GRANTED, expires_in="soon"), "couldn't read"),
    (tokens(GRANTED, refresh_token=""), "lasting sign-in"),
    (KeyError(CODE), "didn't work"),
])
def test_an_exchange_that_fails_says_why(desk, reply, phrase) -> None:
    desk.google.replies = [reply]
    answer(desk.sign_in().start(), code=CODE)
    settle(ID)
    assert phrase in desk.status.detail and desk.shown[-1] == desk.status and get_secret(TOKEN) is None


# ── the owner's Google client ────────────────────────────────────────────

@pytest.mark.parametrize("missing", [CLIENT_ID, CLIENT_SECRET])
def test_a_missing_client_says_what_to_save(desk, missing) -> None:
    delete_secret(missing)
    assert desk.status.state is ConnectorState.DISCONNECTED
    assert f"jarvis secrets set {missing}" in desk.status.detail
    with pytest.raises(ConnectorError, match=missing):
        desk.sign_in().start()


def test_a_swapped_client_id_never_reaches_a_web_address(desk) -> None:
    set_secret(CLIENT_ID, SECRET)
    with pytest.raises(ConnectorError, match="should end in") as refusal:
        desk.sign_in().start()
    assert SECRET not in str(refusal.value)


# ── access tokens ────────────────────────────────────────────────────────

def test_an_access_token_is_reused_and_refreshed_shortly_before_it_expires(desk) -> None:
    desk.google.replies = [tokens(GRANTED, "one"), tokens(GRANTED, "two"), tokens(GRANTED, "three")]
    assert desk.signed_in().access_token() == "one"
    assert desk.google.form() == {"client_id": CLIENT, "client_secret": SECRET, "grant_type": "refresh_token",
                                  "refresh_token": REFRESH}
    desk.clock.advance(minutes=57)
    assert desk.sign_in().access_token() == "one"
    desk.clock.advance(minutes=1)
    assert desk.sign_in().access_token() == "two"
    desk.sign_in().discard_access_token()
    assert desk.sign_in().access_token() == "three"


def test_threads_share_one_refresh(desk) -> None:
    desk.google.replies = [tokens(GRANTED)]  # a second refresh would have no reply
    sign_in, together, got = desk.signed_in(), threading.Barrier(8), []

    def ask() -> None:
        together.wait(10)
        got.append(sign_in.access_token())

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert got == [ACCESS] * 8 and len(desk.google.requests) == 1


def test_a_refused_refresh_ends_the_sign_in(desk) -> None:
    desk.google.replies = [refused("invalid_grant")]
    with pytest.raises(NeedsSignIn):
        desk.signed_in().access_token()
    assert get_secret(TOKEN) is None and desk.shown == [desk.status]
    assert desk.status.state is ConnectorState.DISCONNECTED and "connect again" in desk.status.detail


@pytest.mark.parametrize("reply", [httpx.ConnectError("down"), httpx.ReadTimeout("slow"), httpx.Response(500),
                                   httpx.Response(400, text="?"), httpx.Response(200, text="[]"),
                                   refused("invalid_client", 401)])
def test_any_other_failure_keeps_the_sign_in(desk, reply) -> None:
    desk.google.replies = [reply, tokens(GRANTED)]
    with pytest.raises(ConnectorError) as failure:
        desk.signed_in().access_token()
    assert not isinstance(failure.value, NeedsSignIn)
    assert get_secret(TOKEN) == REFRESH and desk.sign_in().access_token() == ACCESS


# ── signing out ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("reply", [httpx.Response(200), refused("invalid_token")])
def test_disconnecting_revokes_and_forgets(desk, reply) -> None:
    desk.google.replies = [tokens(GRANTED), reply]
    desk.signed_in().access_token()
    desk.sign_in().disconnect()
    assert str(desk.google.requests[-1].url) == f"https://{TOKEN_HOST}/revoke"
    assert desk.google.form() == {"token": REFRESH}
    assert get_secret(TOKEN) is None and desk.status == Status(ConnectorState.DISCONNECTED)
    with pytest.raises(NeedsSignIn):
        desk.sign_in().access_token()


@pytest.mark.parametrize("reply", [httpx.ConnectError("down"), httpx.Response(503), refused("invalid_request")])
def test_a_failed_revoke_still_forgets_and_says_so(desk, reply) -> None:
    desk.google.replies = [reply]
    desk.signed_in().disconnect()
    assert get_secret(TOKEN) is None and "myaccount.google.com" in desk.status.detail


def test_disconnecting_when_signed_out_contacts_nobody(desk) -> None:
    desk.sign_in().disconnect()
    assert desk.google.requests == [] and desk.status == Status(ConnectorState.DISCONNECTED)


@pytest.mark.parametrize(("reply", "still_there"), [
    (httpx.Response(200), False),
    (refused("invalid_token"), True),  # only this sign-in had ended, so Google revoked nothing
    (httpx.ConnectError("down"), True),
])
def test_revoking_ends_the_other_google_sign_ins_too(desk, reply, still_there) -> None:
    other = GoogleSignIn("letters", SCOPES, desk.context())
    set_secret("GOOGLE_LETTERS_TOKEN", "invented-other-refresh")
    desk.google.replies = [reply]
    desk.signed_in().disconnect()
    assert (get_secret("GOOGLE_LETTERS_TOKEN") is not None) is still_there
    assert (other.status().state is ConnectorState.CONNECTED) is still_there
    assert ("another Google connector" in other.status().detail) is not still_there


# ── nothing leaks ────────────────────────────────────────────────────────

class Agenda(Connector):
    manifest = Manifest(id=ID, name="Agenda", description="A pretend Google connector.", tier="api", auth="google",
                        hosts=(TOKEN_HOST,), opens=(SIGN_IN_HOST,),
                        actions=(ActionSpec("list", "List", "List nothing.", NoArgs),))

    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self.google = GoogleSignIn(ID, SCOPES, ctx)

    def status(self) -> Status:
        return self.google.status()

    def authenticate(self) -> str:
        return self.google.start()

    def disconnect(self) -> None:
        self.google.disconnect()


@pytest.fixture
def agenda(desk, monkeypatch):
    monkeypatch.setattr(runtime, "current", replace(
        runtime.current, open_link=lambda url: None, transport=desk.google.transport, now=desk.clock))
    with registry.registered(Agenda):
        yield desk


def test_the_service_audits_a_sign_in_that_ends_after_the_request(agenda, jarvis, factory, bus) -> None:
    agenda.google.replies = [tokens(GRANTED), httpx.Response(200)]
    page = jarvis.connect_connector(ID).url
    jarvis.db.close()
    jarvis.db.bind = None  # any use of the finished request's session now fails
    answer(page, code=CODE)
    settle(ID)
    assert [event.state for event in bus.of(ConnectorStatus)] == ["disconnected", "connected"]
    with factory() as db:
        later = Jarvis(db, bus)
        assert [(a.kind, a.summary, a.ok) for a in later.connector_activity(ID)] == [
            ("request", f"POST {TOKEN_HOST}/token → 200", True)]
        assert later.disconnect_connector(ID).state == "disconnected"
        assert later.connector_activity(ID)[0].summary == f"POST {TOKEN_HOST}/revoke → 200"


def test_disconnecting_one_google_connector_updates_the_others_on_screen(agenda, jarvis, bus) -> None:
    jarvis.connectors()  # the panel lists them all when it opens
    set_secret(TOKEN, REFRESH)
    set_secret("GOOGLE_EMAIL_TOKEN", "invented-other-refresh")
    agenda.google.replies = [httpx.Response(200)]
    jarvis.disconnect_connector(ID)
    shown = {event.connector_id: event for event in bus.of(ConnectorStatus)}
    assert shown[ID].state == shown["email"].state == "disconnected"
    assert "another Google connector" in shown["email"].detail and shown[ID].detail == ""
    assert "media" not in shown


@pytest.mark.parametrize("reply", [tokens(GRANTED), refused("invalid_grant"), KeyError(CODE)])
def test_no_token_code_or_verifier_is_written_anywhere(agenda, jarvis, bus, caplog, capfd, reply) -> None:
    caplog.set_level(logging.DEBUG)
    agenda.google.replies = [reply, httpx.Response(200)]
    page = jarvis.connect_connector(ID).url
    verifier = google_sign_in._SHARED[ID].attempt.verifier
    answer(page, code=CODE)
    settle(ID)
    memory = repr(google_sign_in._SHARED)
    jarvis.disconnect_connector(ID)

    audited = str([row.details for row in jarvis.db.query(AuditEvent)])
    urls = str([str(request.url) for request in agenda.google.requests])
    written = "\n".join([audited, caplog.text, *capfd.readouterr(), memory, str(bus.events), urls])
    for private in (CODE, ACCESS, REFRESH, SECRET, verifier):
        assert private not in written
