"""A temporary address on this PC that waits for one answer from the browser.

It listens on 127.0.0.1 only and takes nothing but the answer that carries the right `state`.
It never logs: the address the browser asks for holds the sign-in code.
"""

from __future__ import annotations

import socketserver
from collections.abc import Callable
from dataclasses import dataclass, field
from hmac import compare_digest
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlsplit

#: How often a waiting listener checks whether it should stop.
POLL_SECONDS = 0.5
#: Browsers may open a spare connection and send nothing on it.
SILENT_CONNECTION_SECONDS = 3


@dataclass(frozen=True)
class Answer:
    """What the browser brought back: a code, or the reason there is none."""

    code: str = field(default="", repr=False)
    error: str = ""


def read_answer(target: str, state: str) -> Answer | None:
    """The answer in a request for `target`, or None if it isn't one to our question."""
    url = urlsplit(target)
    query = parse_qs(url.query)
    given = query.get("state", [""])[0]
    if url.path != "/" or not compare_digest(given.encode(), state.encode()):
        return None
    answer = Answer(code=query.get("code", [""])[0], error=query.get("error", [""])[0])
    return answer if answer.code or answer.error else None


class _Handler(BaseHTTPRequestHandler):
    server: LoopbackListener
    timeout = SILENT_CONNECTION_SECONDS

    def do_GET(self) -> None:  # noqa: N802 - the name http.server looks for
        answer = read_answer(self.path, self.server.state)
        if answer is None:
            self._reply(404, "Nothing here.")
            return
        self.server.answer = answer
        self._reply(200, "Jarvis has the answer. You can close this tab.")

    def _reply(self, status: int, text: str) -> None:
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        """Stay silent: the request line holds the code."""


class LoopbackListener(socketserver.TCPServer):
    """Listens from the moment it is made; `wait` answers the browser and closes it."""

    def __init__(self, state: str) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.timeout = POLL_SECONDS
        self.state = state
        self.answer: Answer | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def wait(self, keep_waiting: Callable[[], bool]) -> Answer | None:
        """The first valid answer, or None once `keep_waiting` says to stop."""
        with self:
            while self.answer is None and keep_waiting():
                self.handle_request()
        return self.answer

    def handle_error(self, request: object, client_address: object) -> None:
        """A broken connection isn't an answer, so keep waiting (the default prints a traceback)."""
