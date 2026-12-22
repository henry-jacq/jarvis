"""What redBus, Zepto and Rapido share: they open a page, and the owner does the rest there."""

from __future__ import annotations

from typing import Annotated

from pydantic import AfterValidator, Field

from jarvis.engine.connectors.base import ActionResult, ConnectorContext, Say
from jarvis.kernel.events import ResultItem


def _one_line(text: str) -> str:
    return " ".join(text.split())


#: A place or an item as the owner said it, on one line. It is shown, never put into a link.
Words = Annotated[str, Field(max_length=200), AfterValidator(_one_line)]


def open_page(ctx: ConnectorContext, link: str, say: Say, title: str, details: dict[str, str | None]) -> ActionResult:
    """Open the page here and return it for the phone, with the details the owner gave as rows."""
    rows = [ResultItem(title=value, subtitle=label) for label, value in details.items() if value]
    ctx.open_link(link)
    return ActionResult(say, title=title, items=rows, link=link)
