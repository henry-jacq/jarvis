"""Secrets (API keys, tokens): the OS keyring first, the environment as a fallback.

Lookup order for a name such as ``GEMINI_API_KEY``:

1. the OS keyring (Windows Credential Manager, macOS Keychain, Secret Service), service ``jarvis``;
2. a process environment variable (servers, CI, containers);
3. the repo's ``.env`` file, with a warning: plaintext files are for settings, not secrets.
   ``jarvis secrets import`` moves such keys into the keyring.

Values are never logged.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

import keyring
from keyring.errors import KeyringError

from jarvis.kernel.config import ENV_FILE

log = logging.getLogger(__name__)

SERVICE = "jarvis"
#: A client id isn't secret by itself, but it belongs with its client secret.
SECRET_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_CLIENT_ID")

_warned: set[str] = set()


def is_secret_name(name: str) -> bool:
    return name.upper().endswith(SECRET_SUFFIXES)


def _dotenv(path: Path | str | None = None) -> dict[str, str]:
    try:
        from dotenv import dotenv_values

        return {k: v for k, v in dotenv_values(path or ENV_FILE).items() if v}
    except Exception:  # missing or unreadable file
        return {}


def _from_keyring(name: str) -> str | None:
    try:
        return keyring.get_password(SERVICE, name) or None
    except KeyringError as exc:
        log.debug("Keyring unavailable for %s: %s", name, exc)
        return None


def get_secret(name: str | None) -> str | None:
    """Return the secret called `name`, or None if it isn't set anywhere."""
    if not name:
        return None
    if value := _from_keyring(name):
        return value
    dotenv_value = _dotenv().get(name)
    env_value = os.environ.get(name) or None
    if env_value and env_value != dotenv_value:
        return env_value  # a real environment variable, not one loaded from .env
    if dotenv_value:
        if name not in _warned:
            _warned.add(name)
            log.warning("%s is read from .env; move it to the OS keyring with `jarvis secrets import`.", name)
        return dotenv_value
    return env_value


def set_secret(name: str, value: str) -> None:
    keyring.set_password(SERVICE, name, value)


def delete_secret(name: str) -> bool:
    try:
        keyring.delete_password(SERVICE, name)
        return True
    except keyring.errors.PasswordDeleteError:
        return False


@dataclass(frozen=True)
class SecretStatus:
    name: str
    source: str  # "keyring", "environment", ".env" or "missing"


def secret_status(names: list[str]) -> list[SecretStatus]:
    """Where each named secret currently comes from (values are not returned)."""
    dotenv = _dotenv()
    result = []
    for name in sorted(set(names)):
        if _from_keyring(name):
            source = "keyring"
        elif os.environ.get(name) and os.environ.get(name) != dotenv.get(name):
            source = "environment"
        elif dotenv.get(name):
            source = ".env"
        else:
            source = "missing"
        result.append(SecretStatus(name, source))
    return result


def dotenv_secret_names(path: Path | str | None = None) -> list[str]:
    return sorted(name for name in _dotenv(path) if is_secret_name(name))


def import_from_dotenv(path: Path | str | None = None) -> list[str]:
    """Move secret-looking entries from `path` into the keyring and remove them from the file.

    Other lines (settings, comments, blank lines) are kept as they are.
    Returns the names that were moved.
    """
    path = Path(path or ENV_FILE)
    values = _dotenv(path)
    moved = [name for name in sorted(values) if is_secret_name(name)]
    if not moved:
        return []
    for name in moved:
        set_secret(name, values[name])
    kept = []
    for line in path.read_text(encoding="utf-8").splitlines(keepends=True):
        key = line.split("=", 1)[0].strip().removeprefix("export ").strip()
        if "=" in line and not line.lstrip().startswith("#") and key in moved:
            continue
        kept.append(line)
    path.write_text("".join(kept), encoding="utf-8")
    return moved
