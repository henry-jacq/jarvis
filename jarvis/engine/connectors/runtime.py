"""How connectors reach the outside world. Tests replace `current`, so none of this is ever real there."""

from __future__ import annotations

import os
import sys
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx


def _open(url: str) -> None:
    """Open a link that `jarvis.kernel.net.check_link` has already passed."""
    if sys.platform == "win32":
        os.startfile(url)
    elif not webbrowser.open(url):
        raise OSError("no browser is available")


@dataclass(frozen=True)
class Runtime:
    open_link: Callable[[str], None] = _open
    #: The transport behind the host guard; None means the real network.
    transport: Callable[[], httpx.BaseTransport | None] = lambda: None
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


current = Runtime()
