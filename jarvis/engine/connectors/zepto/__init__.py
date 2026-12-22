"""Zepto: opens its site for groceries. The owner searches, orders and pays there.

Zepto publishes no link format for a search, and none could be confirmed from its own pages
(2026-12-22), so the home page opens and the item is shown for the owner to type.
"""

from __future__ import annotations

from jarvis.engine.connectors.base import ActionResult, ActionSpec, Args, Connector, Manifest, Say
from jarvis.engine.connectors.hand_off import Words, open_page

HOME = "https://www.zepto.com/"


class GroceryArgs(Args):
    item: Words | None = None


class ZeptoConnector(Connector):
    manifest = Manifest(
        id="zepto",
        name="Zepto",
        description="Opens Zepto so you can order groceries.",
        tier="deeplink",
        opens=("www.zepto.com",),
        actions=(
            ActionSpec(
                "open", "Open Zepto",
                "Open Zepto's site. The user searches, orders and pays there.",
                GroceryArgs,
                intent="shopping.groceries",
                guide=(
                    "Buy groceries or household items, when the user names Zepto or no service. Not cooked meals. "
                    "It only opens Zepto: the user orders and pays there. entities: {item?: what to look for}"
                ),
            ),
        ),
    )

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        assert isinstance(args, GroceryArgs)
        what = f"the search for {args.item}" if args.item else "the search"
        say = Say("hand_off_empty", {"service": self.manifest.name, "what": what})
        return open_page(self.ctx, HOME, say, self.manifest.name, {"Item": args.item})
