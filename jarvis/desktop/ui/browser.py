"""Opening a sign-in page in the owner's browser: HTTPS only, checked here at the last step."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices


def open_https(url: str) -> bool:
    """Open `url` in the default browser. False if it isn't a plain HTTPS address, or nothing opened it.

    The URL is never logged: a sign-in address carries one-time values.
    """
    parsed = QUrl(url, QUrl.ParsingMode.StrictMode)
    if not parsed.isValid() or parsed.scheme() != "https" or not parsed.host() or parsed.userInfo():
        return False
    return bool(QDesktopServices.openUrl(parsed))
