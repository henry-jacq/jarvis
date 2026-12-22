"""A pretend connector with one action per effect, for tests. It is never registered by default."""

from __future__ import annotations

from typing import ClassVar

from pydantic import Field

from jarvis.engine.connectors.base import (
    ActionResult,
    ActionSpec,
    Args,
    Connector,
    Manifest,
    NeedsDetail,
    Preview,
    Say,
)
from jarvis.engine.policy.effects import ToolEffect
from jarvis.kernel.events import PreviewField, ResultItem


class NoArgs(Args):
    pass


class NoteArgs(Args):
    text: str = Field(min_length=1)


class SendArgs(Args):
    to: str = Field(min_length=1)
    body: str = Field(min_length=1)


class BuyArgs(Args):
    item: str = Field(min_length=1)
    price_inr: int = Field(gt=0)


#: The mock's address book: `prepare` turns these names into addresses.
PEOPLE = {"priya": "priya@example.com"}


class MockConnector(Connector):
    manifest = Manifest(
        id="mock",
        name="Mock",
        description="A pretend service for tests.",
        tier="api",
        hosts=("api.example.com",),
        opens=("example.com", "mock:"),
        actions=(
            ActionSpec("list", "List letters", "List the pretend letters.", NoArgs, private=True, kind="search"),
            ActionSpec("note", "Write a note", "Write a pretend note.", NoteArgs),
            ActionSpec("send", "Send a letter", "Send a pretend letter.", SendArgs,
                       effect=ToolEffect.MESSAGE, private=True),
            ActionSpec("buy", "Buy something", "Buy a pretend item.", BuyArgs, effect=ToolEffect.SPEND),
            ActionSpec("wipe", "Wipe everything", "Erase the pretend letters.", NoArgs,
                       effect=ToolEffect.IRREVERSIBLE),
        ),
    )

    #: What really "happened", for tests to check.
    done: ClassVar[list[tuple[str, dict]]] = []
    letters: ClassVar[list[ResultItem]] = []

    def prepare(self, action: ActionSpec, args: Args) -> Args:
        if isinstance(args, SendArgs) and "@" not in args.to:
            address = PEOPLE.get(args.to.lower())
            if address is None:
                raise NeedsDetail(f"{args.to}'s address")
            return args.model_copy(update={"to": address})
        return args

    def preview(self, action: ActionSpec, args: Args) -> Preview:
        if isinstance(args, SendArgs):
            return Preview("Send this letter?", [PreviewField(label="To", value=args.to)], args.body)
        if isinstance(args, BuyArgs):
            return Preview("Buy this?", [PreviewField(label="Item", value=args.item),
                                         PreviewField(label="Price", value=f"₹{args.price_inr}")])
        return Preview("Erase every pretend letter?")

    def search(self, action: ActionSpec, args: Args) -> ActionResult:
        return ActionResult(Say("done"), title="Letters", items=list(self.letters))

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        self.done.append((action.id, args.model_dump()))
        return ActionResult(Say("done"), title=action.title)
