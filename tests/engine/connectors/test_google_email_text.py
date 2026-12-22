"""Turning any mail into plain text, and building the message that goes out."""

from __future__ import annotations

import base64
import email
import email.policy

import pytest

from jarvis.engine.connectors.google_email.gmail import Part
from jarvis.engine.connectors.google_email.people import is_address, mailboxes
from jarvis.engine.connectors.google_email.reading import (
    MAX_ENCODED,
    MAX_TEXT,
    clean,
    header_text,
    html_to_text,
    read,
)
from jarvis.engine.connectors.google_email.writing import build, reply_subject, thread_references
from tests.engine.connectors.fake_gmail import part


def text_of(payload: dict) -> str:
    return read(Part.model_validate(payload)).text


# ── MIME ─────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize(("charset", "label", "text"), [
    ("utf-8", "utf-8", "Grüße ₹500 नमस्ते"),
    ("utf-8", "iso-8859-1", "Grüße, wrongly labelled"),
    ("iso-8859-1", "iso-8859-1", "Grüße"),
    ("cp1252", "windows-1252", "“Quoted” – text"),
    ("shift_jis", "Shift_JIS", "こんにちは"),
    ("iso2022_jp", "ISO-2022-JP", "こんにちは"),
    ("utf-16", "utf-16", "Wide"),
    ("utf-8", "no-such-charset", "Grüße"),
    ("utf-8", "", "Grüße"),
])
def test_charsets(charset, label, text) -> None:
    assert text_of(part("text/plain", text, charset=charset, label=label)) == text


@pytest.mark.parametrize("label", ["utf-8", "no-such-charset", "punycode", "hex", "\"; x"])
def test_bytes_no_charset_explains_are_still_shown(label) -> None:
    assert text_of(part("text/plain", "Grüße", charset="iso-8859-1", label=label)) == "Gr\ufffd\ufffde"


def test_nested_parts_and_the_plain_version_first() -> None:
    page = part("text/html", "<p>Rich</p>")
    related = part("multipart/related", parts=(page, part("image/png", filename="logo.png", attachment_id="a")))
    both = part("multipart/alternative", parts=(part("text/plain", "Plain"), related))
    footer = part("text/plain", "Sent from a list")
    reading = read(Part.model_validate(part("multipart/mixed", parts=(both, footer))))
    assert reading.text == "Plain\n\nSent from a list" and reading.attachments == ("logo.png",) and not reading.cut
    blank = part("multipart/alternative", parts=(part("text/plain", " \n"), related))
    assert text_of(blank) == "Rich"


def test_attachments_are_names_only() -> None:
    reading = read(Part.model_validate(part("multipart/mixed", parts=(
        part("text/plain", "secret notes", filename="notes.txt"),
        part("application/x-msdownload", filename="invoice\u202efdp.exe\r\n", attachment_id="a"),
        part("message/rfc822", parts=(part("text/plain", "forwarded"),)),
    ))))
    assert reading.text == "" and reading.attachments == ("notes.txt", "invoicefdp.exe", "unnamed")


@pytest.mark.parametrize("payload", [
    {}, {"mimeType": "multipart/mixed"}, {"mimeType": "text/plain"},
    {"mimeType": "text/plain", "body": {"data": "A"}},
    {"mimeType": "text/plain", "body": {"data": "é!!"}},
    {"mimeType": "text/calendar", "body": {"data": "QUJD"}},
])
def test_damaged_or_unreadable_mail_is_empty_not_an_error(payload) -> None:
    assert text_of(payload) == ""


def test_huge_mail_is_cut_and_says_so() -> None:
    def cut(payload: dict) -> bool:
        reading = read(Part.model_validate(payload))
        assert len(reading.text) <= MAX_TEXT
        return reading.cut

    assert not cut(part("text/plain", "x" * MAX_TEXT)) and cut(part("text/plain", "x" * (MAX_TEXT + 1)))
    assert cut(part("text/html", "<i></i>" * MAX_ENCODED + "the end"))  # little text, but not all of it read
    assert cut(part("text/plain", attachment_id="too-big-to-inline"))


# ── HTML ─────────────────────────────────────────────────────────────────────

def test_html_becomes_what_a_reader_would_see() -> None:
    page = """<!DOCTYPE html><html><head><title>T</title><style>p{color:red}</style></head><body>
      <!-- a comment --><h1>Order&nbsp;ready</h1><p>Hello <b>Priya</b>,<br>see&hellip;</p>
      <table><tr><td>Tea</td><td>₹90</td></tr><tr><td>Milk</td><td>₹30</td></tr></table>
      <a href="https://evil.example.net/track?id=1">Click here</a><img src="https://evil.example.net/p.gif" alt="x">
      <script>alert("no")</script></body></html>"""
    assert text_of(part("text/html", page)) == (
        "Order ready\n\nHello Priya,\nsee…\n\nTea ₹90\n\nMilk ₹30\n\nClick here")


@pytest.mark.parametrize("hidden", [
    '<div style="display:none">{}</div>', '<div style="DISPLAY : none !important">{}</div>',
    '<span style="color:red;visibility:hidden">{}</span>', '<p hidden>{}</p>', '<p style="opacity:0">{}</p>',
    '<p style="display:/**/none">{}</p>', '<div style="mso-hide:all">{}</div>',
    '<div hidden><div>a</div>{}</div>', '<div hidden/>{}</div>',
    "<script>{}</script>", "<style>{}</style>", "<!-- {} -->", "<svg><text>{}</text></svg>",
    "<template><p>{}</p></template>", "<title>{}</title>", '<iframe srcdoc="{}">{}</iframe>',
])
def test_hidden_text_is_dropped_and_the_rest_stays(hidden) -> None:
    text = html_to_text("<p>Before</p>" + hidden.replace("{}", "SECRET") + "<p>After</p>")
    assert "SECRET" not in text and text.split() == ["Before", "After"]


@pytest.mark.parametrize("shown", [
    '<td style="font-size:0px"><div style="font-size:14px">{}</div></td>',  # how many newsletters are laid out
    '<p style="opacity:0.9">{}</p>', '<br hidden><p>{}</p>', '<img style="display:none"><p>{}</p>', "<p>{}",
    "<b>{}</i></b>",
])
def test_ordinary_markup_is_not_mistaken_for_hidden(shown) -> None:
    assert html_to_text(shown.replace("{}", "Visible")).strip() == "Visible"


# ── characters ───────────────────────────────────────────────────────────────

def test_hidden_characters_go_and_real_scripts_stay() -> None:
    assert clean("a\u200bb\u202ec\x00d\ufeff\u00ad\u034fe\ud800") == "abcde"
    assert clean("x\u200c\u200c y") == "x y"
    assert clean("one\r\ntwo\rthree\tfour") == "one\ntwo\nthree\tfour"
    for text in ("क्‍ष", "नमस्ते", "👩\u200d💻", "עברית", "é"):
        assert clean(text) == text


@pytest.mark.parametrize(("raw", "text"), [
    ("Hello", "Hello"), ("=?utf-8?b?4KSo4KSu4KS44KWN4KSk4KWH?=", "नमस्ते"), ("नमस्ते", "नमस्ते"),
    ("=?utf-8?q?Hi=0D=0ABcc=3A_x?=", "Hi Bcc: x"), ("=?no-such?q?x?=", "=?no-such?q?x?="),
    ("=?utf-8?b?abcde?=", "=?utf-8?b?abcde?="), ("a\r\n b", "a b"), ("", ""),
])
def test_headers_become_one_plain_line(raw, text) -> None:
    assert header_text(raw) == text


# ── addresses ────────────────────────────────────────────────────────────────

def test_address_headers() -> None:
    header = '"Sharma, Priya" <p@example.com>, =?utf-8?q?R=C3=A9mi?= <r@example.com>'
    assert [str(box) for box in mailboxes(header)] == ["Sharma, Priya <p@example.com>", "Rémi <r@example.com>"]
    assert mailboxes("Priya <p@example.com>, broken") == [] and mailboxes("(" * 5000) == []
    assert mailboxes("undisclosed-recipients:;") == [] and mailboxes("a@example.com," * 5000) == []


def test_address_rules() -> None:
    for good in ("a@example.com", "first.last+tag@mail.example.co.in", "o'brien@example.com",
                 "x@xn--bcher-kva.example"):
        assert is_address(good), good
    for bad in ("a@1.2.3.4", '"a b"@example.com', "a..b@example.com", "a@example..com", "a@example.com\n",
                "a@" + "b" * 64 + ".com", "a@" + "b.c" * 100 + ".com"):
        assert not is_address(bad), bad


# ── building ─────────────────────────────────────────────────────────────────

def test_a_built_message_reads_back_the_same() -> None:
    subject = "नमस्ते " * 30 + "a" * 70 + " ₹500 " + "b" * 70 + " end"
    body = "Line\n.\nFrom here  \n" + "é" * 2000
    raw = build("me@example.com", ["a@example.com", "b@example.com"], subject, body)
    raw.decode("ascii")
    assert max(len(line) for line in raw.split(b"\r\n")) <= 78 and b"\n" not in raw.replace(b"\r\n", b"")
    parsed = email.message_from_bytes(raw, policy=email.policy.default)
    assert parsed["Subject"] == subject and parsed["To"] == "a@example.com, b@example.com"
    assert parsed.get_content().replace("\r\n", "\n") == body + "\n"


@pytest.mark.parametrize("field", ["sender", "to", "subject"])
def test_the_builder_itself_refuses_line_breaks(field) -> None:
    values = {"sender": "me@example.com", "to": ["a@example.com"], "subject": "Hi"}
    bad = "x@example.com\r\nBcc: evil@example.net"
    with pytest.raises(ValueError, match="CR|line"):
        build(**values | {field: [bad] if field == "to" else bad}, body="x")


def test_long_threads_keep_whole_ids() -> None:
    known = " ".join(f"<{'a' * 80}{number}@example.com>" for number in range(40))
    references = thread_references(known + " junk <bad id> <last@example.com>", "<last@example.com>")
    ids = references.split()
    assert len(ids) == 20 and ids[-1] == "<last@example.com>" and ids.count("<last@example.com>") == 1
    raw = build("me@example.com", ["a@example.com"], "Re: x", "x", "<last@example.com>", references)
    assert b"=?" not in raw and max(len(line) for line in raw.split(b"\r\n")) <= 998
    assert email.message_from_bytes(raw, policy=email.policy.default)["References"].split() == ids


@pytest.mark.parametrize(("subject", "reply"), [
    ("Lunch", "Re: Lunch"), ("Re: Lunch", "Re: Lunch"), ("RE:re : Re: Lunch", "Re: Lunch"),
    ("Fwd: Re: Lunch", "Re: Fwd: Re: Lunch"), ("Regarding: tea", "Re: Regarding: tea"),
    ("=?utf-8?q?x?=", "Re: = ?utf-8?q?x?="), ("", "Re:"), ("Re:", "Re:")])
def test_a_reply_has_one_re(subject, reply) -> None:
    assert reply_subject(subject) == reply


def test_padding_after_base64_is_optional() -> None:
    for text in ("a", "ab", "abc"):
        data = base64.urlsafe_b64encode(text.encode()).decode()
        for form in (data, data.rstrip("=")):
            assert text_of({"mimeType": "text/plain", "body": {"data": form}}) == text
