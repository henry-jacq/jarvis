"""Google sign-in for one connector: Google's page in the browser, answered on a temporary local address.

Calendar and Email each sign in separately with only their own permissions, so each keeps its
own refresh token in the OS keyring. Access tokens stay in memory.

    start() -> Google's page -> http://127.0.0.1:<port> -> code + PKCE verifier -> refresh token

Everything after `start()` returns happens on its own thread, which ends by saving the refresh
token or by leaving a reason for `status()` to show. Connectors are built per call, so what a
sign-in must remember between calls is kept in `_SHARED`.

Google revokes per project, not per token: `disconnect()` on one connector also ends the others'
sign-ins, so theirs are forgotten too. A sign-in that only went wrong is dropped here and never revoked.

Follows https://developers.google.com/identity/protocols/oauth2/native-app (read 2026-12-22).
"""

from __future__ import annotations

import logging
import secrets
import threading
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from hashlib import sha256
from urllib.parse import urlencode

import httpx
from pydantic import BaseModel, Field, ValidationError

from jarvis.engine.connectors.base import ConnectorContext, ConnectorError, NeedsSignIn, Status
from jarvis.engine.connectors.loopback import Answer, LoopbackListener
from jarvis.kernel.events import ConnectorState
from jarvis.kernel.secrets import delete_secret, get_secret, set_secret

log = logging.getLogger(__name__)

#: Put this in the manifest's `opens`: the page where the user signs in.
SIGN_IN_HOST = "accounts.google.com"
#: Put this in the manifest's `hosts`: where tokens are exchanged, refreshed and revoked.
TOKEN_HOST = "oauth2.googleapis.com"

#: What the owner saves once, from their own Google Cloud project (`jarvis secrets set <name>`).
CLIENT_ID = "GOOGLE_CLIENT_ID"
CLIENT_SECRET = "GOOGLE_CLIENT_SECRET"
_CLIENT_ID_ENDING = ".apps.googleusercontent.com"

SIGN_IN_PAGE = f"https://{SIGN_IN_HOST}/o/oauth2/v2/auth"
TOKEN_URL = f"https://{TOKEN_HOST}/token"
REVOKE_URL = f"https://{TOKEN_HOST}/revoke"

#: How long to wait for the owner to finish in the browser.
SIGN_IN_WAIT = timedelta(minutes=5)
#: Refresh an access token this long before it expires, so it can't run out mid-request.
REFRESH_EARLY = timedelta(minutes=2)

_BAD_CLIENT = frozenset({"invalid_client", "unauthorized_client", "deleted_client"})

_NOT_TOLD = "Signed out here, but Google couldn't be told: see myaccount.google.com/connections"
_ENDED_WITH_ANOTHER = "Google ended this sign-in when another Google connector was disconnected. Connect again."


class _Revoked(Enum):
    """What became of a sign-in we asked Google to revoke."""

    NOW = auto()
    #: It had ended before, so Google changed nothing.
    ALREADY = auto()
    FAILED = auto()


class _Tokens(BaseModel):
    """Google's answer to an exchange or a refresh."""

    access_token: str = Field(min_length=1, repr=False)
    expires_in: int = Field(gt=0)
    refresh_token: str = Field(default="", repr=False)
    scope: str = ""


class _Refusal(BaseModel):
    error: str = ""


@dataclass(frozen=True)
class _Client:
    """The owner's Google client, from their own Google Cloud project."""

    id: str
    secret: str = field(repr=False)


@dataclass(frozen=True)
class _Attempt:
    """One trip to the browser."""

    listener: LoopbackListener
    verifier: str = field(repr=False)
    deadline: datetime


@dataclass
class _Shared:
    """What one connector's sign-in remembers between calls, in memory only.

    The lock covers every change, so two threads never refresh at once and a late answer can't
    overwrite a newer sign-in. `status()` reads without it, so it never waits for the network.
    """

    lock: threading.Lock = field(default_factory=threading.Lock)
    access_token: str = field(default="", repr=False)
    refresh_at: datetime = datetime.min.replace(tzinfo=UTC)
    attempt: _Attempt | None = None
    problem: str = ""


_SHARED: dict[str, _Shared] = {}


def _token_name(connector_id: str) -> str:
    """The keyring entry that holds a connector's refresh token."""
    return f"GOOGLE_{connector_id.upper()}_TOKEN"


def _challenge(verifier: str) -> str:
    """The PKCE S256 challenge for `verifier`."""
    return urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()


def _google_client() -> _Client:
    """The saved client. Raises `ConnectorError` saying what the owner still has to save."""
    client_id, client_secret = get_secret(CLIENT_ID), get_secret(CLIENT_SECRET)
    if not client_id:
        raise ConnectorError(f"Google isn't set up yet. Run: jarvis secrets set {CLIENT_ID}")
    if not client_secret:
        raise ConnectorError(f"Google isn't set up yet. Run: jarvis secrets set {CLIENT_SECRET}")
    if not client_id.endswith(_CLIENT_ID_ENDING):  # the two are easily swapped, and this one goes in a web address
        raise ConnectorError(f"{CLIENT_ID} should end in {_CLIENT_ID_ENDING}. Save it again.")
    return _Client(client_id, client_secret)


def _refusal(response: httpx.Response) -> str:
    """Google's error code, or "" if the answer can't be read."""
    try:
        return _Refusal.model_validate_json(response.content).error
    except ValidationError:
        return ""


class GoogleSignIn:
    def __init__(self, connector_id: str, scopes: tuple[str, ...], ctx: ConnectorContext) -> None:
        self._connector_id = connector_id
        self._scopes = scopes
        self._ctx = ctx
        self._token_name = _token_name(connector_id)
        self._shared = _SHARED.setdefault(connector_id, _Shared())

    # ── what connectors use ──────────────────────────────────────────────

    def status(self) -> Status:
        """Whether there is a sign-in to use. Offline: it only looks for the saved token."""
        try:
            _google_client()
        except ConnectorError as problem:
            return Status(ConnectorState.DISCONNECTED, str(problem))
        if get_secret(self._token_name):
            return Status(ConnectorState.CONNECTED)
        if self._shared.attempt is not None:
            return Status(ConnectorState.DISCONNECTED, "Waiting for you to sign in, in the browser.")
        return Status(ConnectorState.DISCONNECTED, self._shared.problem)

    def start(self) -> str:
        """Start waiting for the answer and return the page to open. Raises `ConnectorError` if it can't."""
        client = _google_client()
        state = secrets.token_urlsafe(32)
        try:
            listener = LoopbackListener(state)
        except OSError:
            raise ConnectorError("I couldn't open a local address for Google's answer.") from None
        attempt = _Attempt(listener, secrets.token_urlsafe(64), self._ctx.now() + SIGN_IN_WAIT)
        with self._shared.lock:
            self._shared.attempt, self._shared.problem = attempt, ""  # an earlier attempt stops itself
        threading.Thread(target=self._complete, args=(attempt,), daemon=True,
                         name=f"google-sign-in-{self._connector_id}").start()
        self._ctx.status_changed()
        return f"{SIGN_IN_PAGE}?" + urlencode({
            "client_id": client.id,
            "redirect_uri": listener.url,
            "response_type": "code",
            "scope": " ".join(self._scopes),
            "code_challenge": _challenge(attempt.verifier),
            "code_challenge_method": "S256",
            "state": state,
        })

    def access_token(self) -> str:
        """A token for the `Authorization: Bearer` header, refreshed when needed. Raises `NeedsSignIn`."""
        with self._shared.lock:
            refresh_token = get_secret(self._token_name)
            if not refresh_token:
                raise NeedsSignIn("Sign in to Google first.")
            if not self._shared.access_token or self._ctx.now() >= self._shared.refresh_at:
                self._refresh(refresh_token)
            return self._shared.access_token

    def discard_access_token(self) -> None:
        """Google refused the current access token: get a new one next time."""
        with self._shared.lock:
            self._shared.access_token = ""

    def disconnect(self) -> None:
        """Revoke the sign-in at Google and forget it here, even if Google can't be told."""
        outcome = _Revoked.ALREADY
        with self._shared.lock:
            self._shared.attempt = None
            token = get_secret(self._token_name)
            try:
                if token:
                    outcome = self._revoke(token)
            finally:
                self._forget(_NOT_TOLD if outcome is _Revoked.FAILED else "")
        if outcome is _Revoked.NOW:
            self._forget_others()

    def _forget_others(self) -> None:
        """Google has just ended every sign-in of the project, so the others' tokens are dead."""
        for connector_id, shared in list(_SHARED.items()):
            if connector_id == self._connector_id:
                continue
            with shared.lock:
                if get_secret(_token_name(connector_id)):
                    delete_secret(_token_name(connector_id))
                    shared.access_token, shared.problem = "", _ENDED_WITH_ANOTHER

    # ── the sign-in thread ───────────────────────────────────────────────

    def _complete(self, attempt: _Attempt) -> None:
        """Wait for the browser and finish the sign-in. The owner sees any problem in the status."""
        problem = ""
        try:
            answer = attempt.listener.wait(lambda: self._is_current(attempt) and self._ctx.now() < attempt.deadline)
            if self._is_current(attempt):
                self._accept(attempt, answer)
        except ConnectorError as exc:
            problem = str(exc)
        except Exception as exc:  # noqa: BLE001 - nobody is left to raise to, and its text could hold a token
            log.error("Google sign-in for %s failed: %s", self._connector_id, type(exc).__name__)
            problem = "The sign-in didn't work. Please try again."
        with self._shared.lock:
            if not self._is_current(attempt):
                return
            self._shared.attempt, self._shared.problem = None, problem
        self._ctx.status_changed()

    def _is_current(self, attempt: _Attempt) -> bool:
        """False once a newer sign-in or a disconnect has taken this one's place."""
        return self._shared.attempt is attempt

    def _accept(self, attempt: _Attempt, answer: Answer | None) -> None:
        if answer is None:
            raise ConnectorError("The sign-in took too long. Please try again.")
        if answer.error:
            raise ConnectorError("The sign-in was declined on Google's page.")
        tokens = self._ask_google({"grant_type": "authorization_code", "code": answer.code,
                                   "code_verifier": attempt.verifier, "redirect_uri": attempt.listener.url})
        if set(self._scopes) - set(tokens.scope.split()):
            raise ConnectorError("A permission was left unticked. Connect again and tick every box.")
        if not tokens.refresh_token:
            raise ConnectorError("Google didn't send a lasting sign-in. Please try again.")
        with self._shared.lock:
            if self._is_current(attempt):
                set_secret(self._token_name, tokens.refresh_token)
                self._keep_access_token(tokens)

    # ── tokens (the caller holds the lock, except for _ask_google) ───────

    def _refresh(self, refresh_token: str) -> None:
        try:
            tokens = self._ask_google({"grant_type": "refresh_token", "refresh_token": refresh_token})
        except NeedsSignIn as gone:
            self._forget(str(gone))
            self._ctx.status_changed()
            raise
        self._keep_access_token(tokens)

    def _keep_access_token(self, tokens: _Tokens) -> None:
        self._shared.access_token = tokens.access_token
        self._shared.refresh_at = self._ctx.now() + timedelta(seconds=tokens.expires_in) - REFRESH_EARLY

    def _forget(self, problem: str) -> None:
        delete_secret(self._token_name)
        self._shared.access_token, self._shared.problem = "", problem

    def _ask_google(self, form: dict[str, str]) -> _Tokens:
        """Exchange a code or a refresh token. `NeedsSignIn` means Google no longer accepts it."""
        client = _google_client()
        try:
            with self._ctx.http() as http:
                response = http.post(TOKEN_URL, data={"client_id": client.id, "client_secret": client.secret, **form})
        except httpx.HTTPError:
            # Not passed on as it is: after a confirmation, a timeout would read as "it may have been done".
            raise ConnectorError("I couldn't reach Google to check the sign-in. Try again in a minute.") from None
        if response.status_code == 200:
            try:
                return _Tokens.model_validate_json(response.content)
            except ValidationError:
                raise ConnectorError("Google sent an answer I couldn't read. Try again in a minute.") from None
        error = _refusal(response)
        if error == "invalid_grant":
            raise NeedsSignIn("Google no longer accepts this sign-in. Please connect again.")
        if error in _BAD_CLIENT:
            raise ConnectorError(f"Google didn't accept {CLIENT_ID} and {CLIENT_SECRET}. Check both.")
        raise ConnectorError("Google couldn't check the sign-in. Try again in a minute.")

    def _revoke(self, token: str) -> _Revoked:
        """Tell Google. The token goes in the body, never in the address."""
        try:
            with self._ctx.http() as http:
                response = http.post(REVOKE_URL, data={"token": token})
        except httpx.HTTPError:
            return _Revoked.FAILED
        if response.status_code == 200:
            return _Revoked.NOW
        return _Revoked.ALREADY if _refusal(response) == "invalid_token" else _Revoked.FAILED
