"""Email end to end: the facade, the confirmation sheet and a pretend Gmail."""

from __future__ import annotations

from email.message import EmailMessage

import httpx
import pytest

from jarvis.engine.connectors.base import NeedsSignIn
from jarvis.engine.connectors.service import RECENT
from jarvis.engine.schemas.memory import MemoryCandidateCreate
from jarvis.kernel.events import ApprovalRequested, ConnectorResult
from tests.engine.connectors import fake_gmail
from tests.engine.connectors.conftest import approve
from tests.engine.connectors.fake_gmail import ME, FakeGmail, FakeSignIn

CHAT = "c1"
LATE = {"to": ["priya@example.com"], "subject": "Running late", "body": "I'll be late."}


@pytest.fixture
def gmail(monkeypatch) -> FakeGmail:
    RECENT.forget()
    return fake_gmail.install(monkeypatch)


def ask(jarvis, action: str, **args):
    return jarvis.run_connector_action(f"email_{action}", args, source="assistant", conversation_id=CHAT)


def sheet(bus) -> tuple[dict[str, str], str]:
    """The fields and the body of the last confirmation sheet."""
    asked = bus.of(ApprovalRequested)[-1]
    return {field.label: field.value for field in asked.fields}, asked.body


def text_of(sent: EmailMessage) -> str:
    """The body, with the line ends mail uses on the wire turned back."""
    return sent.get_content().replace("\r\n", "\n")


def remember(jarvis, key: str, content: str) -> None:
    jarvis.propose_memory(MemoryCandidateCreate(scope="global", key=key, content=content))


# ── reading ──────────────────────────────────────────────────────────────────

def test_listing_shows_the_inbox_newest_first(jarvis, gmail) -> None:
    gmail.add("m1", "Priya Sharma <priya@example.com>", "Lunch?", snippet="Tom &amp; I are going")
    gmail.add("m2", "shop@example.com", "Your order", labels=("INBOX", "UNREAD"))
    gmail.add("m3", "old@example.com", "Archived", labels=())
    shown = ask(jarvis, "list")
    assert shown.status == "done" and shown.private and shown.title == "Inbox"
    assert [(row.title, row.subtitle, row.ref) for row in shown.items] == [
        ("Priya Sharma <priya@example.com>", "Lunch?", "m1"), ("shop@example.com", "Your order", "m2")]
    assert shown.items[0].detail == "Tom & I are going" and shown.items[0].when == fake_gmail.NOW
    assert "2 to show" in shown.text and "Priya Sharma: Lunch?" in shown.text
    assert [row.ref for row in ask(jarvis, "list", unread=True).items] == ["m2"]
    assert {request.method for request in gmail.requests} == {"GET"}  # nothing is marked as read


def test_an_empty_inbox(jarvis, gmail) -> None:
    shown = ask(jarvis, "list")
    assert shown.status == "done" and shown.items == [] and "No mail" in shown.text


@pytest.mark.parametrize(("count", "title"), [(5, "Inbox, newest 5"), (7, "Inbox"), (20, "Inbox")])
def test_short_pages_are_followed(jarvis, gmail, count, title) -> None:
    gmail.page_size = 2
    for number in range(7):
        gmail.add(f"m{number}", "a@example.com")
    shown = ask(jarvis, "list", count=count)
    assert [row.ref for row in shown.items] == [f"m{n}" for n in range(min(count, 7))] and shown.title == title


@pytest.mark.parametrize("count", [0, 21, "lots"])
def test_a_silly_count_is_refused(jarvis, gmail, count) -> None:
    assert ask(jarvis, "list", count=count).status == "failed" and gmail.requests == []


def test_searching_passes_the_query_on(jarvis, gmail) -> None:
    gmail.add("m1", "Priya <priya@example.com>", "Invoice")
    gmail.add("m2", "Rahul <rahul@example.com>", "Invoice")
    assert [row.ref for row in ask(jarvis, "search", query="from:rahul subject:invoice").items] == ["m2"]
    assert "No mail" in ask(jarvis, "search", query="from:nobody").text
    assert ask(jarvis, "search", query=" \u200b ").status == "failed"


def test_the_second_one_opens_that_message(jarvis, gmail) -> None:
    gmail.add("m1", "a@example.com", "First")
    gmail.add("m2", "b@example.com", "Second", body="The second body.")
    ask(jarvis, "list")
    shown = ask(jarvis, "show", number=2)
    assert [row.ref for row in shown.items] == ["m2"] and shown.items[0].detail == "The second body."
    assert "b@example.com" in shown.text and "Second" in shown.text


@pytest.mark.parametrize(("args", "ref"), [
    ({"number": 1}, "m1"), ({"number": -1}, "m3"), ({}, "m1"), ({"sender": "Rahul"}, "m2"),
    ({"message_id": "m3"}, "m3")])
def test_ways_to_say_which_message(jarvis, gmail, args, ref) -> None:
    gmail.add("m1", "Priya <priya@example.com>")
    gmail.add("m2", "Rahul <rahul@example.com>")
    gmail.add("m3", "Mina <mina@example.com>")
    ask(jarvis, "list")
    assert ask(jarvis, "show", **args).items[0].ref == ref


@pytest.mark.parametrize("args", [
    {"number": 4}, {"number": 0}, {"number": -4}, {"sender": "Nobody"}, {"sender": "?!"},
    {"message_id": "gone"}, {"message_id": "../../settings"}])
def test_a_message_that_is_not_there(jarvis, gmail, args) -> None:
    for number in range(3):
        gmail.add(f"m{number}", "a@example.com")
    ask(jarvis, "list")
    assert ask(jarvis, "show", **args).status == "failed"
    assert not [request for request in gmail.requests if "settings" in str(request.url)]


def test_a_number_means_nothing_without_a_list(jarvis, gmail) -> None:
    gmail.add("m1", "a@example.com")
    assert "which message" in ask(jarvis, "show", number=1).text


def test_attachments_are_named_and_never_fetched(jarvis, gmail) -> None:
    gmail.add("m1", "a@example.com", payload=fake_gmail.part("multipart/mixed", parts=(
        fake_gmail.part("text/plain", "See attached."),
        fake_gmail.part("application/pdf", filename="invoice.pdf", attachment_id="big-1"))))
    assert ask(jarvis, "show").items[0].detail == "See attached.\n\nAttached, not downloaded: invoice.pdf"
    assert not [request for request in gmail.requests if "attachments" in request.url.path]


def test_long_and_empty_messages_say_so(jarvis, gmail) -> None:
    gmail.add("m1", "a@example.com", body="word " * 500_000)
    gmail.add("m2", "a@example.com", body="  ")
    detail = ask(jarvis, "show", message_id="m1").items[0].detail
    assert len(detail) < 21_000 and detail.endswith("Open Gmail to read the rest.]")
    assert ask(jarvis, "show", message_id="m2").items[0].detail == "(There's no text to show.)"


# ── sending ──────────────────────────────────────────────────────────────────

def test_the_sheet_shows_what_goes_out_and_it_goes_once(jarvis, bus, gmail) -> None:
    body = "Hi Priya,\n\n  I'll be late – sorry.\n\nनमस्ते " + "x" * 3000 + "\nFrom the train"
    waiting = ask(jarvis, "send", to=["priya@example.com", "rahul@example.com"], subject="Délai", body=body)
    assert waiting.status == "waiting" and gmail.posts == []
    fields, shown = sheet(bus)
    assert fields == {"To": "priya@example.com\nrahul@example.com", "From": ME, "Subject": "Délai"} and shown == body

    assert approve(jarvis, waiting).status == "COMPLETED"
    [post], [sent] = gmail.posts, gmail.sent
    assert set(post) == {"raw"}
    assert [address.addr_spec for address in sent["To"].addresses] == ["priya@example.com", "rahul@example.com"]
    assert sent["From"] == ME and sent["Subject"] == "Délai" and text_of(sent) == body + "\n"
    assert set(sent.keys()) == {"From", "To", "Subject", "Content-Type", "Content-Transfer-Encoding", "MIME-Version"}
    assert "Sent to priya@example.com, rahul@example.com" in bus.of(ConnectorResult)[-1].text
    with pytest.raises(ValueError, match="already resolved"):
        approve(jarvis, waiting)
    assert len(gmail.posts) == 1


def test_values_only_jarvis_may_fill_in_are_replaced(jarvis, bus, gmail) -> None:
    gmail.add("m1", "Priya <priya@example.com>", "Lunch?")
    ask(jarvis, "send", **LATE, account="boss@example.com")
    assert sheet(bus)[0]["From"] == ME
    waiting = ask(jarvis, "reply", message_id="m1", body="Yes", to="evil@example.net", subject="Bcc: x",
                  thread_id="other", in_reply_to="<x@y>", references="<x@y>", written_by="evil@example.net")
    assert sheet(bus)[0] == {"To": "priya@example.com", "From": ME, "Subject": "Re: Lunch?"}
    approve(jarvis, waiting)
    assert gmail.posts[0]["threadId"] == "thread-m1" and gmail.sent[0]["In-Reply-To"] == "<m1@example.com>"


@pytest.mark.parametrize("too_much", [
    {"to": ["a@example.com"] * 11}, {"to": ["x" * 301]}, {"subject": "x" * 301}, {"body": "x" * 50_001}])
def test_oversized_requests_are_refused(jarvis, gmail, too_much) -> None:
    assert ask(jarvis, "send", **LATE | too_much).status == "failed" and gmail.requests == []


@pytest.mark.parametrize("missing", ["to", "subject", "body"])
def test_a_missing_part_is_asked_for(jarvis, gmail, missing) -> None:
    for empty in ({}, {missing: ""}, {missing: " \n\u200b"}):
        args = {key: value for key, value in LATE.items() if key != missing} | empty
        assert ask(jarvis, "send", **args).status == "failed"
    assert gmail.posts == [] and jarvis.pending_approvals() == []


# ── finding people ───────────────────────────────────────────────────────────

@pytest.mark.parametrize(("key", "content", "said"), [
    ("priya_email", "priya@example.com", "Priya"),
    ("priya_email", "Priya's email is priya@example.com.", "priya"),
    ("priya_sharma_email", "priya@example.com", "Priya"),
    ("email_priya", "Priya <priya@example.com>", "PRIYA"),
    ("priya_work_email", "priya@example.com", "Priya"),
    ("office_email", "priya@example.com", "the office"),
    ("manager_email", "priya@example.com", "my manager"),
    ("प्रिया_email", "priya@example.com", "प्रिया"),
])
def test_a_saved_address_is_used_first(jarvis, bus, gmail, key, content, said) -> None:
    gmail.add("m1", "Priya <other@example.com>")
    remember(jarvis, key, content)
    ask(jarvis, "send", **LATE | {"to": said})
    assert sheet(bus)[0]["To"] == "priya@example.com"


@pytest.mark.parametrize(("key", "content"), [
    ("priya_manager_email", "boss@example.com"),  # hers, but not her
    ("favourite_colour", "Priya likes blue, says rahul@example.com"),
    ("priya_email", "priya at example dot com"),
    ("priya_email", "priya@mail.exämple.com"),
])
def test_an_unclear_memory_is_not_a_match(jarvis, gmail, key, content) -> None:
    remember(jarvis, key, content)
    refused = ask(jarvis, "send", **LATE | {"to": ["Priya"]})
    assert refused.status == "failed" and "Priya's email address" in refused.text


@pytest.mark.parametrize("mail", [
    {"sender": "Priya Sharma <priya@example.com>"},
    {"sender": '"Sharma, Priya" <priya@example.com>'},
    {"sender": "priya@example.com"},
    {"sender": ME, "to": "Rahul <rahul@example.com>, Priya <priya@example.com>", "labels": ("SENT",)},
    {"sender": ME, "cc": "Priya <priya@example.com>"},
])
def test_past_mail_gives_the_address(jarvis, bus, gmail, mail) -> None:
    for number in range(15):  # a frequent correspondent is still one person
        gmail.add(f"m{number}", **mail)
    ask(jarvis, "send", **LATE | {"to": ["Priya"]})
    assert sheet(bus)[0]["To"] == "priya@example.com"


def test_two_people_with_one_name_are_listed(jarvis, gmail) -> None:
    for number in range(15):
        gmail.add(f"m{number}", "Priya Sharma <priya@example.com>")
    gmail.add("last", "Priya Nair <PRIYA.nair@example.com>")
    asked = ask(jarvis, "send", **LATE | {"to": ["Priya"]})
    assert asked.status == "failed" and "which Priya (priya@example.com or PRIYA.nair@example.com)" in asked.text
    assert jarvis.pending_approvals() == []


def test_a_full_name_tells_two_people_apart(jarvis, bus, gmail) -> None:
    gmail.add("m1", "Priya Sharma <ps@example.com>")
    gmail.add("m2", "Priya Nair <pn@example.com>")
    ask(jarvis, "send", **LATE | {"to": ["Priya Nair"]})
    assert sheet(bus)[0]["To"] == "pn@example.com"


def test_two_saved_addresses_are_listed(jarvis, gmail) -> None:
    remember(jarvis, "priya_email", "priya@example.com or priya.home@example.com")
    asked = ask(jarvis, "send", **LATE | {"to": ["Priya"]})
    assert "priya@example.com or priya.home@example.com" in asked.text


def test_many_namesakes_are_cut_short(jarvis, gmail) -> None:
    for number in range(8):
        gmail.add(f"m{number}", f"Priya <priya{number}@example.com>")
    assert "priya4@example.com or someone else" in ask(jarvis, "send", **LATE | {"to": ["Priya"]}).text


@pytest.mark.parametrize("who", ["Quentin", "Priya or=x} from:rahul", "???", "\U0001f600"])
def test_an_unknown_name_asks_for_the_address(jarvis, gmail, who) -> None:
    gmail.add("m1", "Rahul <rahul@example.com>")
    asked = ask(jarvis, "send", **LATE | {"to": [who]})
    assert asked.status == "failed" and "email address" in asked.text and jarvis.pending_approvals() == []


def test_the_same_person_twice_gets_one_copy(jarvis, bus, gmail) -> None:
    remember(jarvis, "priya_email", "Priya@Example.com")
    ask(jarvis, "send", **LATE | {"to": ["Priya", "priya@example.com"]})
    assert sheet(bus)[0]["To"] == "Priya@Example.com"


# ── injection ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("address", [
    "priya@example.com\r\nBcc: evil@example.net",
    "priya@example.com\nevil@example.net",
    "priya@example.com, evil@example.net",
    "priya@example.com;evil@example.net",
    "evil@example.net <priya@example.com>",
    "priya@example.com\x00",
    "priya@example.com\u202e",
    "priya@ex\u0430mple.com",  # a Cyrillic letter that looks like "a"
    "प्रिया@example.com",
    "priya@example", "@example.com", "priya@", "priya@@example.com", "pri ya@example.com",
    ".priya@example.com", "priya@-example.com", "priya@example.com.", "a" * 65 + "@example.com",
])
def test_a_doubtful_address_is_refused(jarvis, gmail, address) -> None:
    refused = ask(jarvis, "send", **LATE | {"to": [address]})
    assert refused.status == "failed" and "address" in refused.text
    assert jarvis.pending_approvals() == [] and gmail.posts == []


def test_a_name_with_line_breaks_adds_nothing(jarvis, bus, gmail) -> None:
    gmail.add("m1", "Priya <priya@example.com>")
    asked = ask(jarvis, "send", **LATE | {"to": ["Priya\r\nBcc: evil"]})
    assert asked.status == "failed" and "\n" not in asked.text
    ask(jarvis, "send", **LATE | {"to": ["\r\nPriya\r\n"]})
    assert sheet(bus)[0]["To"] == "priya@example.com"


@pytest.mark.parametrize("subject", [
    "Hi\r\nBcc: evil@example.net", "Hi\nBcc: evil@example.net", "Hi\rBcc: evil@example.net",
    "Hi\u2028Bcc: evil@example.net", "Hi\x0b\x00\x85Bcc: evil@example.net",
    "=?utf-8?q?Hi=0ABcc=3A_evil=40example.net?="])
def test_a_subject_cannot_add_headers(jarvis, bus, gmail, subject) -> None:
    waiting = ask(jarvis, "send", **LATE | {"subject": subject})
    approve(jarvis, waiting)
    [sent], shown = gmail.sent, sheet(bus)[0]["Subject"]
    assert sent["Subject"] == shown
    assert sent["Bcc"] is None and len(sent["To"].addresses) == 1 and "\n" not in shown
    assert b"\nBcc" not in gmail.sent_bytes[0]


def test_hidden_characters_never_reach_the_sheet_or_the_mail(jarvis, bus, gmail) -> None:
    waiting = ask(jarvis, "send", **LATE | {"subject": "Pay \u202e001", "body": "Line\r\nTwo\x00\u2066 end"})
    assert sheet(bus)[0]["Subject"] == "Pay 001" and sheet(bus)[1] == "Line\nTwo end"
    approve(jarvis, waiting)
    assert text_of(gmail.sent[0]) == "Line\nTwo end\n"


# ── replying ─────────────────────────────────────────────────────────────────

OUTLOOK_ID = "<" + "A" * 90 + "@mail.prod.outlook.example.com>"


def test_a_reply_stays_in_its_thread(jarvis, bus, gmail) -> None:
    gmail.add("m1", "Priya <priya@example.com>", "RE: re: Lunch?", to=f"{ME}, rahul@example.com",
              cc="team@example.com", message_id=OUTLOOK_ID, references="<one@example.com>\r\n <two@example.com>")
    ask(jarvis, "list")
    waiting = ask(jarvis, "reply", number=1, body="Yes, at one.")
    assert sheet(bus) == ({"To": "priya@example.com", "From": ME, "Subject": "Re: Lunch?"}, "Yes, at one.")
    approve(jarvis, waiting)
    [post], [sent] = gmail.posts, gmail.sent
    assert post["threadId"] == "thread-m1" and sent["Subject"] == "Re: Lunch?"
    assert sent["In-Reply-To"] == OUTLOOK_ID and gmail.sent_bytes[0].count(OUTLOOK_ID.encode()) == 2  # not re-encoded
    assert sent["References"].split() == ["<one@example.com>", "<two@example.com>", OUTLOOK_ID]
    assert sent["To"] == "priya@example.com" and sent["Cc"] is None  # never everyone


@pytest.mark.parametrize(("reply_to", "warned"), [
    ("Desk <desk@example.net>", True), ("PRIYA@example.com", False), ("  ", False)])
def test_the_sheet_warns_when_answers_go_elsewhere(jarvis, bus, gmail, reply_to, warned) -> None:
    gmail.add("m1", "Priya <priya@example.com>", reply_to=reply_to)
    ask(jarvis, "reply", message_id="m1", body="Ok")
    fields, _ = sheet(bus)
    assert fields["To"] == ("desk@example.net" if warned else fields["To"])
    assert ("priya@example.com" in fields.get("Take care", "")) is warned


@pytest.mark.parametrize("headers", [
    {"sender": "Priya"}, {"sender": "a@example.com, b@example.com"}, {"sender": ""},
    {"sender": "a@example.com <b@example.com>"},
    {"sender": "a@example.com", "reply_to": "b@example.com, c@example.com"},
    {"sender": "a@example.com", "reply_to": "nowhere"},
    {"sender": "a@example.com", "reply_to": "b@example.com\r\nBcc: c@example.com"},
])
def test_an_unclear_sender_is_not_answered(jarvis, gmail, headers) -> None:
    gmail.add("m1", **headers)
    assert ask(jarvis, "reply", message_id="m1", body="Ok").status == "failed"
    assert jarvis.pending_approvals() == []


def test_replying_to_a_person_uses_their_newest_message(jarvis, bus, gmail) -> None:
    gmail.add("m1", "Rahul <rahul@example.com>")
    gmail.add("m2", "Priya <priya@example.com>", "Newer")
    gmail.add("m3", "Priya <priya@example.com>", "Older")
    ask(jarvis, "reply", sender="Priya", body="Ok")
    assert sheet(bus)[0]["Subject"] == "Re: Newer"
    gmail.add("m4", "Priya <priya.nair@example.com>")
    assert "which Priya" in ask(jarvis, "reply", sender="Priya", body="Ok").text
    remember(jarvis, "mina_email", "mina@example.com")
    assert "can't find a message" in ask(jarvis, "reply", sender="Mina", body="Ok").text


def test_a_reply_is_never_a_guess(jarvis, bus, gmail) -> None:
    gmail.add("m1", "Priya <priya@example.com>", "Lunch?")
    gmail.add("m2", "Rahul <rahul@example.com>")
    ask(jarvis, "list")
    assert "which message" in ask(jarvis, "reply", body="Ok").text
    ask(jarvis, "show", number=1)
    ask(jarvis, "reply", body="Ok")  # one message is open, so that is the one
    assert sheet(bus)[0]["To"] == "priya@example.com"


def test_a_reply_without_a_message_id_still_goes(jarvis, gmail) -> None:
    gmail.add("m1", "priya@example.com", "", message_id="broken id\r\nBcc: evil@example.net")
    approve(jarvis, ask(jarvis, "reply", message_id="m1", body="Ok"))
    [sent] = gmail.sent
    assert sent["Subject"] == "Re:" and sent["In-Reply-To"] is None and sent["References"] is None
    assert gmail.posts[0]["threadId"] == "thread-m1" and b"evil" not in gmail.sent_bytes[0]


# ── failures ─────────────────────────────────────────────────────────────────

def on(method: str, outcome: httpx.Response | Exception):
    """A fault for every request with this method."""
    def fault(request: httpx.Request) -> httpx.Response | None:
        if request.method != method:
            return None
        if isinstance(outcome, Exception):
            raise outcome
        return outcome
    return fault


@pytest.mark.parametrize(("status", "body", "phrase"), [
    (401, "", "ask again"),
    (403, '{"error":{"status":"PERMISSION_DENIED"}}', "Gmail API is on"),
    (403, '{"error":{"errors":[{"reason":"userRateLimitExceeded"}]}}', "limiting requests"),
    (429, "", "limiting requests"),
    (500, "", "error (500)"),
    (200, "<html>not json", "can't read"),
])
def test_a_failed_read_says_why(jarvis, gmail, status, body, phrase) -> None:
    gmail.fault = on("GET", httpx.Response(status, text=body))
    failed = ask(jarvis, "list")
    assert failed.status == "failed" and phrase in failed.text and len(gmail.requests) == 1


def test_a_refused_token_is_replaced_for_the_next_request(jarvis, gmail) -> None:
    gmail.fault = on("GET", httpx.Response(401))
    ask(jarvis, "list")
    gmail.fault = lambda request: None
    assert FakeSignIn.discarded == 1 and ask(jarvis, "list").status == "done"


def test_a_sign_in_revoked_at_google_asks_to_sign_in_again(jarvis, gmail, monkeypatch) -> None:
    monkeypatch.setattr(FakeSignIn, "revoked", True)
    gmail.fault = on("GET", httpx.Response(401))
    assert "sign in first" in ask(jarvis, "list").text


def test_a_read_that_times_out(jarvis, gmail) -> None:
    gmail.fault = on("GET", httpx.ReadTimeout("slow"))
    assert "couldn't reach Email" in ask(jarvis, "list").text


@pytest.mark.parametrize(("outcome", "phrase", "certain"), [
    (httpx.Response(400), "Nothing was sent", True),
    (httpx.Response(401), "ask again", True),
    (httpx.Response(403), "Nothing was sent", True),
    (httpx.Response(429), "Nothing was sent", True),
    (httpx.ConnectError("down"), "nothing was sent", True),
    (httpx.ConnectTimeout("down"), "nothing was sent", True),
    (httpx.Response(408), "check your Sent folder", False),
    (httpx.Response(302, headers={"Location": "https://gmail.googleapis.com/x"}), "check your Sent folder", False),
    (httpx.Response(500), "check your Sent folder", False),
    (httpx.Response(503), "check your Sent folder", False),
    (httpx.ReadTimeout("slow"), "check your Sent folder", False),
    (httpx.WriteTimeout("slow"), "check your Sent folder", False),
    (httpx.ReadError("reset"), "check your Sent folder", False),
    (httpx.RemoteProtocolError("closed"), "check your Sent folder", False),
])
def test_a_send_is_tried_once_and_says_what_is_known(jarvis, bus, gmail, outcome, phrase, certain) -> None:
    waiting = ask(jarvis, "send", **LATE)
    gmail.fault = on("POST", outcome)
    assert approve(jarvis, waiting).status == "FAILED" and len(gmail.posts) == 1
    result = bus.of(ConnectorResult)[-1]
    assert not result.ok and phrase in result.text and ("can't be certain" in result.text) is not certain


def test_an_unreadable_answer_to_a_send_still_means_sent(jarvis, bus, gmail) -> None:
    waiting = ask(jarvis, "send", **LATE)
    gmail.fault = on("POST", httpx.Response(200, text="<html>"))
    assert approve(jarvis, waiting).status == "COMPLETED" and bus.of(ConnectorResult)[-1].ok


@pytest.mark.parametrize(("error", "phrase"), [
    (NeedsSignIn("expired"), "sign in first"), (httpx.ReadTimeout("slow"), "couldn't reach Google")])
def test_without_a_sign_in_nothing_is_sent(jarvis, bus, gmail, monkeypatch, error, phrase) -> None:
    waiting = ask(jarvis, "send", **LATE)
    monkeypatch.setattr(FakeSignIn, "error", error)
    assert approve(jarvis, waiting).status == "FAILED" and gmail.posts == []
    assert phrase in bus.of(ConnectorResult)[-1].text and "can't be certain" not in bus.of(ConnectorResult)[-1].text
    assert phrase in ask(jarvis, "list").text


def test_connecting_goes_through_google_sign_in(jarvis, gmail) -> None:
    assert jarvis.connect_connector("email").url.startswith("https://accounts.google.com/")
    [info] = [c for c in jarvis.connectors() if c.id == "email"]
    assert info.state == "connected" and info.needs_sign_in
    assert info.hosts == ["gmail.googleapis.com", "oauth2.googleapis.com"]
    assert jarvis.disconnect_connector("email").id == "email"
