"""The service token: every client presents it; it lives in the OS keyring.

Generated once with `secrets.token_urlsafe` and stored as ``SERVICE_TOKEN`` through
`jarvis.kernel.secrets`. ``JARVIS_SERVICE_TOKEN`` in the environment overrides it
(CI, containers). Requests carry ``Authorization: Bearer <token>``; WebSocket clients
may pass ``?token=`` instead, because browsers cannot set headers on a WebSocket.
"""

from __future__ import annotations

import hmac
import os
import secrets as std_secrets

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from jarvis.kernel import secrets

TOKEN_NAME = "SERVICE_TOKEN"
TOKEN_ENV = "JARVIS_SERVICE_TOKEN"

_cached: str | None = None


def service_token(create: bool = True) -> str | None:
    """The token clients must present; created and stored in the keyring on first use."""
    global _cached
    if override := os.environ.get(TOKEN_ENV):
        return override
    if _cached:
        return _cached
    token = secrets.get_secret(TOKEN_NAME)
    if not token and create:
        token = std_secrets.token_urlsafe(32)
        secrets.set_secret(TOKEN_NAME, token)
    _cached = token
    return token


def reset_cache() -> None:
    global _cached
    _cached = None


def _bearer(value: str | None) -> str | None:
    if value and value[:7].lower() == "bearer ":
        return value[7:].strip()
    return None


def is_authorized(connection: HTTPConnection) -> bool:
    presented = _bearer(connection.headers.get("authorization"))
    if presented is None and connection.scope.get("type") == "websocket":
        presented = connection.query_params.get("token")
    expected = service_token()
    return bool(presented and expected) and hmac.compare_digest(presented.encode(), expected.encode())


def require_token(connection: HTTPConnection) -> None:
    """FastAPI dependency for every protected REST route."""
    if not is_authorized(connection):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid service token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
