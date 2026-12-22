"""redBus: opens the buses between two cities on a date. The owner chooses, books and pays there.

Between two cities it knows (`cities.py`), the route page opens with the date filled in. For
anywhere else the home page opens and the trip is shown for the owner to type.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from jarvis.engine.connectors.base import ActionResult, ActionSpec, Args, Connector, Manifest, NeedsDetail, Say
from jarvis.engine.connectors.hand_off import Words, open_page
from jarvis.engine.connectors.redbus.cities import find_city

HOME = "https://www.redbus.in/"


class BusArgs(Args):
    origin: Words | None = None
    destination: Words | None = None
    travel_date: date | None = None


class RedbusConnector(Connector):
    manifest = Manifest(
        id="redbus",
        name="redBus",
        description="Opens redBus so you can book a bus.",
        tier="deeplink",
        opens=("www.redbus.in",),
        actions=(
            ActionSpec(
                "open", "Open redBus",
                "Open redBus, at the buses between two cities if it can. The user chooses, books and pays there.",
                BusArgs,
                intent="travel.bus",
                guide=(
                    "Find or book a bus between cities, when the user names redBus or no service. It only opens "
                    "redBus: the user books and pays there. entities: {origin?: city, destination?: city, "
                    "travel_date?: YYYY-MM-DD}; write cities in English letters"
                ),
            ),
        ),
    )

    def prepare(self, action: ActionSpec, args: Args) -> Args:
        assert isinstance(args, BusArgs)
        today = self.ctx.now().astimezone(ZoneInfo(self.ctx.timezone)).date()
        if args.travel_date and args.travel_date < today:
            raise NeedsDetail("a travel date that hasn't passed")
        return args

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        assert isinstance(args, BusArgs)
        route = route_link(args)
        say = Say("hand_off_filled" if route else "hand_off_empty",
                  {"service": self.manifest.name, "what": _trip(args)})
        return open_page(self.ctx, route or HOME, say, self.manifest.name, {
            "From": args.origin, "To": args.destination, "Date": _day(args.travel_date)})


def route_link(args: BusArgs) -> str | None:
    """The page for this route, or None if a city isn't known. Nothing the owner said goes into it as text."""
    origin, destination = find_city(args.origin), find_city(args.destination)
    if origin is None or destination is None or origin == destination:
        return None
    page = f"{HOME}bus-tickets/{origin.slug}-to-{destination.slug}"
    if args.travel_date is None:
        return page
    return page + "?" + urlencode({
        "fromCityId": origin.id, "fromCityName": origin.name,
        "toCityId": destination.id, "toCityName": destination.name,
        "onward": f"{args.travel_date:%d-%b-%Y}",
    })


def _trip(args: BusArgs) -> str:
    words = ["the trip"]
    if args.origin:
        words.append(f"from {args.origin}")
    if args.destination:
        words.append(f"to {args.destination}")
    if args.travel_date:
        words.append(f"on {_day(args.travel_date)}")
    return " ".join(words)


def _day(value: date | None) -> str | None:
    return f"{value:%d %b %Y}" if value else None
