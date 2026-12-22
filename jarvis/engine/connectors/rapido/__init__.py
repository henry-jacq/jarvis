"""Rapido: opens its site for a bike taxi, auto or cab. The owner enters the trip and books there.

Rapido publishes no link that carries a pickup or a drop, so the page always opens empty.
"""

from __future__ import annotations

from jarvis.engine.connectors.base import ActionResult, ActionSpec, Args, Connector, Manifest, Say
from jarvis.engine.connectors.hand_off import Words, open_page

HOME = "https://www.rapido.bike/"


class RideArgs(Args):
    pickup: Words | None = None
    drop: Words | None = None


class RapidoConnector(Connector):
    manifest = Manifest(
        id="rapido",
        name="Rapido",
        description="Opens Rapido so you can book a bike taxi, auto or cab.",
        tier="deeplink",
        opens=("www.rapido.bike",),
        actions=(
            ActionSpec(
                "open", "Open Rapido",
                "Open Rapido's site. The user enters the trip and books it there.",
                RideArgs,
                intent="travel.ride",
                guide=(
                    "Get a bike taxi, auto or cab ride, when the user names Rapido or no service. It only opens "
                    "Rapido: the user enters the trip and books there. entities: {pickup?: place, drop?: place}"
                ),
            ),
        ),
    )

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        assert isinstance(args, RideArgs)
        say = Say("hand_off_empty", {"service": self.manifest.name, "what": _trip(args)})
        return open_page(self.ctx, HOME, say, self.manifest.name, {"Pickup": args.pickup, "Drop": args.drop})


def _trip(args: RideArgs) -> str:
    words = ["the trip"]
    if args.pickup:
        words.append(f"from {args.pickup}")
    if args.drop:
        words.append(f"to {args.drop}")
    return " ".join(words)
