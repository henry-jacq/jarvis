"""The cities whose redBus route pages are known.

redBus publishes no link format, and its spellings can't be worked out from a city's name
("tirupathi", "mysore"). Each row was read from the addresses of redBus's own route pages in
web search results on 2026-12-22, for example:

    /bus-tickets/mumbai-to-goa?fromCityId=462&fromCityName=Mumbai&toCityId=210&toCityName=Goa&onward=09-Oct-2026

To add a city, search for one of its routes on redBus and copy the three values.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class City:
    name: str
    #: Its spelling in a route page's address.
    slug: str
    id: int


#: By name in lower case.
CITIES = {city.name.lower(): city for city in (
    City("Ahmedabad", "ahmedabad", 551),
    City("Bangalore", "bangalore", 122),
    City("Bhopal", "bhopal", 979),
    City("Chandigarh", "chandigarh", 833),
    City("Chennai", "chennai", 123),
    City("Coimbatore", "coimbatore", 141),
    City("Dehradun", "dehradun", 777),
    City("Delhi", "delhi", 733),
    City("Digha", "digha", 74706),
    City("Ernakulam", "ernakulam", 216),
    City("Goa", "goa", 210),
    City("Hyderabad", "hyderabad", 124),
    City("Indore", "indore", 313),
    City("Jaipur", "jaipur", 807),
    City("Kolkata", "kolkata", 74820),
    City("Lucknow", "lucknow", 1439),
    City("Madurai", "madurai", 126),
    City("Manali", "manali", 757),
    City("Mangaluru", "mangalore", 95222),
    City("Mumbai", "mumbai", 462),
    City("Mysore", "mysore", 129),
    City("Nagpur", "nagpur", 624),
    City("Pondicherry", "pondicherry", 233),
    City("Pune", "pune", 130),
    City("Salem", "salem", 602),
    City("Shirdi", "shirdi", 403),
    City("Surat", "surat", 473),
    City("Thiruvananthapuram", "thiruvananthapuram", 71425),
    City("Tirupati", "tirupathi", 71756),
    City("Trichy", "tiruchirapalli", 71929),
    City("Vijayawada", "vijayawada", 134),
    City("Visakhapatnam", "visakhapatnam", 248),
)}

#: Other names for the cities above.
_ALSO_CALLED = {
    "bengaluru": "bangalore",
    "calcutta": "kolkata",
    "mangalore": "mangaluru",
    "mysuru": "mysore",
    "new delhi": "delhi",
    "puducherry": "pondicherry",
    "tiruchirappalli": "trichy",
    "trivandrum": "thiruvananthapuram",
    "vizag": "visakhapatnam",
}


def find_city(name: str | None) -> City | None:
    key = (name or "").lower()
    return CITIES.get(_ALSO_CALLED.get(key, key))
