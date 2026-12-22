"""Whose address is it? Names become addresses here, from saved memories and past mail only.

One match is used, several are listed for the owner to choose from, and none asks for the
address. The whole address is on the confirmation sheet either way.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from email.utils import getaddresses

from jarvis.engine.connectors.base import ConnectorError, NeedsDetail
from jarvis.engine.connectors.google_email.gmail import Gmail, Message
from jarvis.engine.connectors.google_email.reading import header_text, one_line

#: Longer address headers are left unread: a cut one could end in the wrong address.
_MAX_ADDRESS_HEADER = 20_000
_MAX_ADDRESS = 254
_LOCAL = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_ADDRESS = re.compile(rf"(?=.{{1,64}}@){_LOCAL}(?:\.{_LOCAL})*@(?:{_LABEL}\.)+(?=.*[A-Za-z]){_LABEL}")

#: Words in a memory's key that say what it is about, not whose it is ("priya_work_email").
_NOT_A_NAME = frozenset({"my", "the", "email", "mail", "address", "id", "contact", "work", "office", "home",
                         "personal"})
#: Mails read per search, and searches made, before the choices are listed.
_MAILS, _SEARCHES = 10, 5
_CHOICES = 5


@dataclass(frozen=True)
class Mailbox:
    """One person in a mail header."""

    name: str
    address: str

    def __str__(self) -> str:
        return f"{self.name} <{self.address}>" if self.name else self.address


def is_address(text: str) -> bool:
    """A plain `name@example.com` address: ASCII only, so no lookalike letters."""
    return len(text) <= _MAX_ADDRESS and _ADDRESS.fullmatch(text) is not None


def mailboxes(header: str) -> list[Mailbox]:
    """The people in an address header. Empty if any of it is malformed or ambiguous."""
    if len(header) > _MAX_ADDRESS_HEADER:
        return []
    pairs = getaddresses([header])
    if not all(is_address(address) for _, address in pairs):
        return []
    return [Mailbox(header_text(name), address) for name, address in pairs]


def words(text: str) -> list[str]:
    """Lower-case words of letters and digits, in any script."""
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch if ch.isalnum() or unicodedata.category(ch).startswith("M") else " " for ch in text).split()


def find_address(who: str, memories: Mapping[str, str], gmail: Gmail) -> str:
    """The address for a name or an address the owner gave. Raises `NeedsDetail` rather than guess."""
    if "@" in who:
        return _given_address(who)
    name = [word for word in words(who) if word not in ("my", "the")]
    if not name:
        raise NeedsDetail("their email address")
    who = one_line(who)
    found = _in_memories(name, memories) or _in_mail(name, gmail)
    if not found:
        raise NeedsDetail(f"{who}'s email address")
    if len(found) > 1:
        more = " or someone else" if len(found) > _CHOICES else ""
        raise NeedsDetail(f"to know which {who} ({' or '.join(found[:_CHOICES])}{more})")
    return found[0]


def _given_address(text: str) -> str:
    if not text.isascii():
        raise ConnectorError("I can only write to addresses in plain English letters.")
    people = mailboxes(text) if text.isprintable() else []
    if len(people) != 1:
        raise NeedsDetail("a valid email address")
    return people[0].address


def _in_memories(name: list[str], memories: Mapping[str, str]) -> list[str]:
    found: list[str] = []
    for key, content in memories.items():
        owner = [word for word in words(key) if word in name or word not in _NOT_A_NAME]
        if not set(name) <= set(owner):
            continue
        addresses = [token for part in content.split() if is_address(token := part.strip("<>()[]{},;:\"'."))]
        if set(name) != set(owner):
            # "priya_sharma_email" may be Priya's, but "priya_manager_email" isn't: the address must say so.
            addresses = [address for address in addresses if set(name) & set(words(address.partition("@")[0]))]
        found += addresses
    return distinct(found)


def _in_mail(name: list[str], gmail: Gmail) -> list[str]:
    """Everyone called `name` that mail came from or went to.

    Each search leaves out the addresses already found, so a frequent correspondent
    can't hide someone else with the same name.
    """
    phrase = " ".join(name)
    query = f"{{from:({phrase}) to:({phrase}) cc:({phrase})}}"
    found: list[str] = []
    for _ in range(_SEARCHES):
        ids, _more = gmail.find(_MAILS, query)
        seen = [address for message_id in ids for address in _named(name, gmail.headers(message_id))]
        everyone = distinct([*found, *seen])
        new = everyone[len(found):]
        if not new:
            break
        found = everyone
        query += "".join(f' -from:"{a}" -to:"{a}" -cc:"{a}"' for a in new)
    return found


def _named(name: list[str], message: Message) -> list[str]:
    people = [person for header in ("From", "To", "Cc") for person in mailboxes(message.header(header))]
    return [person.address for person in people
            if set(name) <= {*words(person.name), *words(person.address.partition("@")[0])}]


def distinct(addresses: list[str]) -> list[str]:
    """Without repeats, ignoring case, in the order given."""
    seen: dict[str, str] = {}
    for address in addresses:
        seen.setdefault(address.lower(), address)
    return list(seen.values())
