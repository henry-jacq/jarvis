"""Test-wide isolation: nothing touches the real app-data folder or the OS keyring."""

import os
import tempfile

# Must run before any jarvis module reads settings.
os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-home-")

import keyring  # noqa: E402
from keyring.backend import KeyringBackend  # noqa: E402
from keyring.errors import PasswordDeleteError  # noqa: E402


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self) -> None:
        super().__init__()
        self.store: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, username: str) -> str | None:
        return self.store.get((service, username))

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def delete_password(self, service: str, username: str) -> None:
        if self.store.pop((service, username), None) is None:
            raise PasswordDeleteError(username)


TEST_KEYRING = MemoryKeyring()
keyring.set_keyring(TEST_KEYRING)
