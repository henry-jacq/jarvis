"""redBus, Zepto and Rapido open a page and stop there: exact links, odd input and honest wording."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime
from urllib.parse import parse_qs, urlsplit

import pytest

from jarvis.engine.connectors import runtime
from jarvis.engine.connectors.redbus import HOME as REDBUS
from jarvis.engine.connectors.redbus import BusArgs, RedbusConnector, route_link
from jarvis.engine.connectors.redbus.cities import CITIES
from jarvis.engine.connectors.rapido import HOME as RAPIDO
from jarvis.engine.connectors.zepto import HOME as ZEPTO
from jarvis.kernel.events import ConnectorResult
from jarvis.kernel.net import check_link

#: 23:00 UTC on the 21st is already the 22nd in India.
NOW = datetime(2026, 12, 21, 23, 0, tzinfo=UTC)
#: tool name -> a field that takes the owner's words, and the page that opens when it can't be filled in.
HAND_OFFS = {"redbus_open": ("destination", REDBUS), "zepto_open": ("item", ZEPTO), "rapido_open": ("drop", RAPIDO)}
ODD_WORDS = [
    "चेन्नई", "மதுரை", "Chennai&onward=01-Jan-2030", "a#b", "a/b", "../../evil", "x@evil.example.net",
    "https://evil.example.net/", "Chennai?x=1", "%2e%2e%2f", 'a"b\\c', "{address}", "x" * 200,
]


@pytest.fixture
def opened(monkeypatch) -> list[str]:
    links: list[str] = []
    monkeypatch.setattr(runtime, "current", replace(runtime.current, open_link=links.append, now=lambda: NOW))
    return links


def rows(response) -> list[tuple[str, str]]:
    return [(item.subtitle, item.title) for item in response.items]


# ── redBus ───────────────────────────────────────────────────────────────

def test_redbus_opens_the_route_on_the_date(jarvis, bus, opened) -> None:
    done = jarvis.run_connector_action(
        "redbus_open", {"origin": "Mumbai", "destination": "Goa", "travel_date": "2027-01-09"}, source="assistant")
    link = ("https://www.redbus.in/bus-tickets/mumbai-to-goa?fromCityId=462&fromCityName=Mumbai"
            "&toCityId=210&toCityName=Goa&onward=09-Jan-2027")
    assert done.status == "done" and opened == [link] and done.link == link
    assert done.text == "redBus is open for the trip from Mumbai to Goa on 09 Jan 2027, sir; booking it is up to you."
    assert rows(done) == [("From", "Mumbai"), ("To", "Goa"), ("Date", "09 Jan 2027")]
    assert [shown.link for shown in bus.of(ConnectorResult)] == [link]  # the HUD draws it as a QR code


@pytest.mark.parametrize(("origin", "destination", "route"), [
    ("Chennai", "Madurai", "chennai-to-madurai"),
    ("BENGALURU", "mysuru", "bangalore-to-mysore"),  # redBus still uses the old names
    ("New  Delhi", "Tirupati", "delhi-to-tirupathi"),
])
def test_redbus_opens_the_route_without_a_date(jarvis, opened, origin, destination, route) -> None:
    jarvis.run_connector_action("redbus_open", {"origin": origin, "destination": destination})
    assert opened == [f"https://www.redbus.in/bus-tickets/{route}"]


@pytest.mark.parametrize(("args", "trip"), [
    ({}, "the trip"),
    ({"destination": "Madurai"}, "the trip to Madurai"),
    ({"origin": "Chennai", "travel_date": "2026-12-25"}, "the trip from Chennai on 25 Dec 2026"),
    ({"origin": "Chennai", "destination": "Hampi"}, "the trip from Chennai to Hampi"),
    ({"origin": "Bangalore", "destination": "Bengaluru"}, "the trip from Bangalore to Bengaluru"),
])
def test_redbus_opens_its_home_page_when_the_route_is_not_known(jarvis, opened, args, trip) -> None:
    done = jarvis.run_connector_action("redbus_open", args)
    assert opened == [REDBUS] and done.link == REDBUS
    assert done.text == f"redBus is open, sir; you'll have to enter {trip} yourself."


@pytest.mark.parametrize("travel_date", ["2026-12-21", "1999-01-01", "2027-02-30", "2027-13-01", "tomorrow"])
def test_redbus_asks_again_for_a_past_or_impossible_date(jarvis, opened, travel_date) -> None:
    asked = jarvis.run_connector_action(
        "redbus_open", {"origin": "Mumbai", "destination": "Goa", "travel_date": travel_date})
    assert asked.status == "failed" and "travel date" in asked.text and opened == []


def test_redbus_accepts_today_in_india(jarvis, opened) -> None:
    jarvis.run_connector_action("redbus_open", {"origin": "Mumbai", "destination": "Goa", "travel_date": "2026-12-22"})
    assert parse_qs(urlsplit(opened[0]).query)["onward"] == ["22-Dec-2026"]


@pytest.mark.parametrize("words", ODD_WORDS, ids=ascii)
def test_only_known_cities_make_a_route_link(words) -> None:
    assert route_link(BusArgs(origin="Chennai", destination=words, travel_date=date(2027, 1, 9))) is None


def test_every_known_city_makes_a_link_the_manifest_allows() -> None:
    links = [route_link(BusArgs(origin="Chennai", destination=name, travel_date=date(2027, 1, 9)))
             for name in CITIES if name != "chennai"]
    for link in links:
        assert check_link(link, RedbusConnector.manifest.opens) == link
    assert len(set(links)) == len(CITIES) - 1


# ── Zepto and Rapido ─────────────────────────────────────────────────────

@pytest.mark.parametrize(("name", "args", "page", "text", "details"), [
    ("zepto_open", {"item": "milk and eggs"}, "https://www.zepto.com/",
     "Zepto is open, sir; you'll have to enter the search for milk and eggs yourself.", [("Item", "milk and eggs")]),
    ("zepto_open", {}, "https://www.zepto.com/", "Zepto is open, sir; you'll have to enter the search yourself.", []),
    ("rapido_open", {"pickup": "Guindy", "drop": "T Nagar"}, "https://www.rapido.bike/",
     "Rapido is open, sir; you'll have to enter the trip from Guindy to T Nagar yourself.",
     [("Pickup", "Guindy"), ("Drop", "T Nagar")]),
    ("rapido_open", {}, "https://www.rapido.bike/", "Rapido is open, sir; you'll have to enter the trip yourself.", []),
])
def test_the_page_opens_and_the_owner_is_told_what_to_enter(jarvis, opened, name, args, page, text, details) -> None:
    done = jarvis.run_connector_action(name, args)
    assert opened == [page] and done.link == page
    assert done.text == text and rows(done) == details


# ── all three ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("words", ODD_WORDS, ids=ascii)
@pytest.mark.parametrize("name", HAND_OFFS)
def test_odd_words_are_shown_but_never_reach_the_link(jarvis, opened, name, words) -> None:
    field, home = HAND_OFFS[name]
    done = jarvis.run_connector_action(name, {field: words})
    assert opened == [home] and done.link == home
    assert words in done.text and done.items[0].title == words


@pytest.mark.parametrize("name", HAND_OFFS)
def test_line_breaks_are_joined_and_very_long_text_is_refused(jarvis, opened, name) -> None:
    field, _home = HAND_OFFS[name]
    assert jarvis.run_connector_action(name, {field: "one\r\n two\tthree\n"}).items[0].title == "one two three"
    refused = jarvis.run_connector_action(name, {field: "x" * 201})
    assert refused.status == "failed" and len(opened) == 1


@pytest.mark.parametrize("name", HAND_OFFS)
def test_the_manifest_allows_only_opening_one_site(jarvis, opened, name) -> None:
    [info] = [c for c in jarvis.connectors() if name.startswith(c.id)]
    done = jarvis.run_connector_action(name, {})
    assert info.opens == [urlsplit(done.link).hostname]
    assert (info.tier, info.hosts, info.needs_sign_in) == ("deeplink", [], False)
    assert [action.effect for action in info.actions] == ["none"]


@pytest.mark.parametrize(("name", "args"), [
    ("redbus_open", {"origin": "Mumbai", "destination": "Goa", "travel_date": "2027-01-09"}),
    ("redbus_open", {}), ("zepto_open", {"item": "milk"}), ("rapido_open", {"drop": "T Nagar"})])
def test_nothing_claims_a_booking(jarvis, opened, name, args) -> None:
    said = jarvis.run_connector_action(name, args).text
    assert not re.search(r"\b(booked|ordered|paid|confirmed|reserved|on its way|done)\b", said, re.IGNORECASE)


@pytest.mark.parametrize("name", HAND_OFFS)
def test_a_browser_that_does_not_open_is_reported(jarvis, monkeypatch, name) -> None:
    def broken(_url: str) -> None:
        raise OSError("no browser is available")

    monkeypatch.setattr(runtime, "current", replace(runtime.current, open_link=broken, now=lambda: NOW))
    failed = jarvis.run_connector_action(name, {})
    assert failed.status == "failed" and "is open" not in failed.text
