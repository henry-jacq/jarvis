"""Google sign-in for one connector: Google's page in the browser, answered on a temporary local address.

Calendar and Email each sign in separately with only their own permissions, so each keeps its
own refresh token in the OS keyring. Access tokens stay in memory.
"""

from __future__ import annotations

from jarvis.engine.connectors.base import ConnectorContext, Status

#: Put this in the manifest's `opens`: the page where the user signs in.
SIGN_IN_HOST = "accounts.google.com"
#: Put this in the manifest's `hosts`: where tokens are exchanged, refreshed and revoked.
TOKEN_HOST = "oauth2.googleapis.com"


class GoogleSignIn:
    def __init__(self, connector_id: str, scopes: tuple[str, ...], ctx: ConnectorContext) -> None:
        self._connector_id = connector_id
        self._scopes = scopes
        self._ctx = ctx

    def status(self) -> Status:
        """Whether there is a sign-in to use. Offline: it only looks for the saved token."""
        raise NotImplementedError

    def start(self) -> str:
        """Start waiting for the answer and return the page to open. Raises `ConnectorError` if it can't."""
        raise NotImplementedError

    def access_token(self) -> str:
        """A token for the `Authorization: Bearer` header, refreshed when needed. Raises `NeedsSignIn`."""
        raise NotImplementedError

    def disconnect(self) -> None:
        """Revoke the sign-in at Google and forget it here."""
        raise NotImplementedError
