"""Finds saved playlist links among the owner's memories, e.g. `focus_playlist` -> a link."""

from __future__ import annotations

import re

#: A web link or an app link such as "spotify:playlist:...", also inside a sentence.
_LINK = re.compile(r"\b[a-z][a-z0-9+.-]*:\S+", re.IGNORECASE)
_WORD = re.compile(r"[^\W_]+")
#: Words that don't tell one playlist from another.
_FILLER = frozenset({"a", "my", "playlist", "playlists", "the"})


def find_playlists(memories: dict[str, str], name: str) -> list[str]:
    """The links of the saved playlists that fit `name`. An exact name beats a partial one."""
    wanted = _name_words(name)
    saved = [(_name_words(key), _link_in(content))
             for key, content in memories.items() if "playlist" in key.casefold()]
    exact = [link for words, link in saved if link and words == wanted]
    return exact or [link for words, link in saved if link and wanted <= words]


def _name_words(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.casefold())) - _FILLER


def _link_in(content: str) -> str:
    found = _LINK.search(content)
    return found.group().rstrip(".,;)>\"'") if found else ""
