"""Which Start menu entries fit the name the user gave."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

from jarvis.engine.connectors.system.machine import App

Words = list[str]


def find_apps(wanted: str, apps: Iterable[App]) -> list[App]:
    """The apps that fit best: one if the name is clear, several if they fit equally well."""
    offered = _offered(apps)
    exact = [app for app in offered if app.name.casefold() == wanted.casefold()]
    words = _words(wanted)
    if exact or not words:
        return exact
    for fits in _FITS:
        if found := [app for app in offered if fits(words, _words(app.name))]:
            return found
    return []


def _offered(apps: Iterable[App]) -> list[App]:
    """Leave out web links and uninstallers, and keep one entry per name."""
    by_name: dict[str, App] = {}
    for app in apps:
        if "://" not in app.id and "uninstall" not in app.name.casefold():
            by_name.setdefault(app.name.casefold(), app)
    return list(by_name.values())


def _words(name: str) -> Words:
    return re.findall(r"[^\W_]+", name.casefold())


def _same_letters(wanted: Words, name: Words) -> bool:
    """Such as "power point" for "PowerPoint"."""
    return "".join(wanted) == "".join(name)


def _has_every_word(wanted: Words, name: Words) -> bool:
    """Such as "chrome" for "Google Chrome"."""
    return set(wanted) <= set(name)


def _starts_every_word(wanted: Words, name: Words) -> bool:
    """Such as "calc" for "Calculator"."""
    return all(any(word.startswith(start) for word in name) for start in wanted)


def _is_part_of(wanted: Words, name: Words) -> bool:
    """Such as "Microsoft Word" for "Word"."""
    return bool(name) and set(name) <= set(wanted)


#: Best fit first; the first one that finds anything decides.
_FITS: tuple[Callable[[Words, Words], bool], ...] = (
    _same_letters, _has_every_word, _starts_every_word, _is_part_of)
