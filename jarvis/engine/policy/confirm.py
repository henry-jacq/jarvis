"""ConfirmTokens: the only way to approve an on-screen-only action.

The hard rule is that spending money, sending a message or anything irreversible
needs explicit on-screen confirmation, with a token only the UI confirmation
sheet can mint. In the client and service setup that works like this:

1. The desktop is *paired* once: a random ``DESKTOP_PAIRING_KEY`` in the OS keyring,
   shared by the desktop app and the service (same user, same machine).
2. When the confirmation sheet is shown, the desktop proves the pairing with
   ``HMAC-SHA256(pairing key, approval id)`` and the service mints a ConfirmToken:
   random, single use, bound to that approval, valid for two minutes, held in
   memory only.
3. Approving an on-screen-only request requires that token. REST and MCP clients
   hold the service token but not a pairing proof, so they can list and reject
   these requests but never approve them.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets as std_secrets
import threading
import time
from dataclasses import dataclass

from jarvis.kernel import secrets

PAIRING_KEY_NAME = "DESKTOP_PAIRING_KEY"
TOKEN_TTL_SECONDS = 120.0


class ConfirmationRequired(PermissionError):
    """An on-screen-only approval was decided without a valid ConfirmToken."""


def pairing_key(create: bool = True) -> str | None:
    """The desktop pairing secret, created in the OS keyring on first use."""
    key = secrets.get_secret(PAIRING_KEY_NAME)
    if not key and create:
        key = std_secrets.token_urlsafe(32)
        secrets.set_secret(PAIRING_KEY_NAME, key)
    return key


def pairing_proof(approval_id: str, key: str | None = None) -> str:
    """What the desktop sends to mint a token for `approval_id` (the key itself never travels)."""
    key = key or pairing_key(create=True)
    return hmac.new(key.encode(), approval_id.encode(), hashlib.sha256).hexdigest()


def check_pairing_proof(approval_id: str, proof: str | None) -> bool:
    key = pairing_key(create=False)
    if not (key and proof):
        return False
    return hmac.compare_digest(pairing_proof(approval_id, key), proof)


@dataclass(frozen=True)
class _Minted:
    approval_id: str
    expires_at: float


class ConfirmTokens:
    """Single-use, short-lived tokens bound to one approval. In memory only."""

    def __init__(self, ttl: float = TOKEN_TTL_SECONDS, clock=time.monotonic) -> None:
        self._ttl = ttl
        self._clock = clock
        self._tokens: dict[str, _Minted] = {}
        self._lock = threading.Lock()

    def mint(self, approval_id: str) -> str:
        token = std_secrets.token_urlsafe(24)
        now = self._clock()
        with self._lock:
            self._tokens = {t: m for t, m in self._tokens.items() if m.expires_at > now}
            self._tokens[token] = _Minted(approval_id, now + self._ttl)
        return token

    def consume(self, approval_id: str, token: str | None) -> bool:
        """True once for a live token minted for `approval_id`; the token is spent either way."""
        if not token:
            return False
        with self._lock:
            minted = self._tokens.pop(token, None)
        if minted is None or minted.expires_at <= self._clock():
            return False
        return hmac.compare_digest(minted.approval_id.encode(), approval_id.encode())

    @property
    def ttl(self) -> float:
        return self._ttl

    def clear(self) -> None:
        with self._lock:
            self._tokens.clear()


#: The service's tokens (one engine service per user, so one process-wide store).
CONFIRM_TOKENS = ConfirmTokens()
