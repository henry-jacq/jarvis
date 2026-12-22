"""Turning mail into plain text. Everything here is untrusted, so it is only ever text to show.

HTML loses its scripts, styles, links and anything marked as hidden; nothing it points to is
fetched. Characters that are invisible or change the reading direction are dropped.
"""

from __future__ import annotations

import base64
import re
import unicodedata
from dataclasses import dataclass
from email.errors import HeaderParseError
from email.header import decode_header, make_header
from html.parser import HTMLParser

from jarvis.engine.connectors.google_email.gmail import Part

#: The longest body shown. Longer mail is cut, with a note.
MAX_TEXT = 20_000
#: The most base64 text decoded from one part (a multiple of four), so a huge mail stays quick.
MAX_ENCODED = 800_000
MAX_HEADER = 2_000

_CHARSET = re.compile(r"charset\s*=\s*[\"']?([\w.:-]{1,40})", re.IGNORECASE)
#: Codecs Python knows that no mail is written in, and that are very slow on a long text.
_NOT_CHARSETS = frozenset({"idna", "punycode"})

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
#: Characters that draw nothing although Unicode counts them as letters, marks or symbols.
_BLANKS = "\u034f\u115f\u1160\u2800\u3164\uffa0"
_JOINERS = "\u200c\u200d"
#: Joiners matter inside Indian scripts and emoji; anywhere else they are padding.
_STRAY_JOINERS = re.compile(rf"(?<![^\x00-\x7f\s])[{_JOINERS}]+|[{_JOINERS}]+(?![^\x00-\x7f\s])")


def clean(text: str) -> str:
    """`text` without control, invisible or direction-changing characters. Line breaks and tabs stay."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    kept = "".join(ch for ch in text if ch in f"\n\t{_JOINERS}"
                   or (unicodedata.category(ch) not in _HIDDEN_CATEGORIES and ch not in _BLANKS))
    return _STRAY_JOINERS.sub("", kept)


def one_line(text: str) -> str:
    return " ".join(clean(text).split())


def header_text(value: str) -> str:
    """A header as one plain line, with any RFC 2047 encoded words decoded."""
    value = value[:MAX_HEADER]
    if value.isascii():
        try:
            value = str(make_header(decode_header(value)))
        except (HeaderParseError, LookupError, ValueError):
            pass  # an unknown charset, or not really encoded: show it as it came
    return one_line(value)


@dataclass(frozen=True)
class Reading:
    text: str
    #: True when some of the message isn't in `text`.
    cut: bool
    #: Names only; attachments are never downloaded.
    attachments: tuple[str, ...]


def read(payload: Part) -> Reading:
    """The readable text of a message, whatever its structure."""
    leaves = _leaves(payload)
    bodies = [part for part in leaves if _is_text(part)]
    text = _part_text(payload)
    too_big = any(part.body.attachment_id or len(part.body.data) > MAX_ENCODED for part in bodies)
    return Reading(
        text=text[:MAX_TEXT].rstrip(),
        cut=too_big or len(text) > MAX_TEXT,
        attachments=tuple(header_text(part.filename) or "unnamed" for part in leaves if _is_attachment(part)),
    )


def _leaves(part: Part) -> list[Part]:
    if not part.mime_type.lower().startswith("multipart/"):
        return [part]
    return [leaf for child in part.parts for leaf in _leaves(child)]


def _is_attachment(part: Part) -> bool:
    return bool(part.filename) or part.mime_type.lower() == "message/rfc822"


def _is_text(part: Part) -> bool:
    return not _is_attachment(part) and part.mime_type.lower() in ("text/plain", "text/html")


def _part_text(part: Part) -> str:
    kind = part.mime_type.lower()
    if kind.startswith("multipart/"):
        texts = [text for child in part.parts if (text := _part_text(child))]
        if kind == "multipart/alternative":  # the same message in several forms, plainest first
            return texts[0] if texts else ""
        return "\n\n".join(texts)
    if not _is_text(part):
        return ""
    text = _decode(part)
    return _tidy(html_to_text(text) if kind == "text/html" else text)


def _decode(part: Part) -> str:
    raw = _bytes(part.body.data[:MAX_ENCODED])
    # Most mail is UTF-8 whatever it claims, and other text is almost never valid UTF-8 by
    # accident. Charsets built on escape or zero bytes are the exception: trust the label.
    charsets = ["utf-8", _charset(part)]
    if b"\x1b" in raw or b"\x00" in raw:
        charsets.reverse()
    for charset in charsets:
        try:
            return raw.decode(charset)
        except (LookupError, ValueError):
            continue
    return raw.decode("utf-8", "replace")


def _bytes(encoded: str) -> bytes:
    encoded = encoded.rstrip("=")
    try:
        return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except ValueError:  # damaged beyond reading
        return b""


def _charset(part: Part) -> str:
    """The charset the part claims, or UTF-8."""
    label = next((h.value[:MAX_HEADER] for h in part.headers if h.name.lower() == "content-type"), "")
    found = _CHARSET.search(label)
    if found is None or found.group(1).lower() in _NOT_CHARSETS:
        return "utf-8"
    return found.group(1)


def _tidy(text: str) -> str:
    """Runs of spaces and blank lines closed up."""
    lines = [" ".join(line.split()) for line in clean(text).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


# ── HTML ─────────────────────────────────────────────────────────────────────

_DROPPED = frozenset({"script", "style", "head", "title", "template", "svg", "math", "iframe", "object"})
_LINE_TAGS = frozenset({"address", "article", "blockquote", "br", "dd", "div", "dt", "h1", "h2", "h3", "h4", "h5",
                        "h6", "hr", "li", "ol", "p", "pre", "section", "table", "tr", "ul"})
#: Tags without a closing tag: hiding one hides nothing after it.
_VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track",
                   "wbr"})
_HIDING_STYLE = re.compile(r"display:none|visibility:(?:hidden|collapse)|mso-hide:all|opacity:0*(?:\.0+)?%?(?:[;!]|$)")


def _is_hidden(attrs: list[tuple[str, str | None]]) -> bool:
    for name, value in attrs:
        if name == "hidden":
            return True
        if name == "style":
            style = re.sub(r"/\*.*?\*/|\s", "", (value or "").lower())
            if _HIDING_STYLE.search(style):
                return True
    return False


class _TextOnly(HTMLParser):
    """Collects the text a reader would see."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pieces: list[str] = []
        #: The hidden or dropped element being skipped, and how many of its kind are open.
        self._skipping = ""
        self._depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skipping:
            if tag == self._skipping:
                self._depth += 1
        elif tag not in _VOID and (tag in _DROPPED or _is_hidden(attrs)):
            self._skipping, self._depth = tag, 1
        else:
            self._break(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Browsers ignore the slash in "<div/>", so it only counts for tags that never close.
        if tag in _VOID:
            self._break(tag)
        else:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if not self._skipping:
            self._break(tag)
        elif tag == self._skipping:
            self._depth -= 1
            if not self._depth:
                self._skipping = ""

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.pieces.append(re.sub(r"\s+", " ", data))

    def _break(self, tag: str) -> None:
        if self._skipping:
            return
        if tag in _LINE_TAGS:
            self.pieces.append("\n")
        elif tag in ("td", "th"):
            self.pieces.append(" ")


def html_to_text(html: str) -> str:
    parser = _TextOnly()
    parser.feed(html)
    parser.close()
    return "".join(parser.pieces)
