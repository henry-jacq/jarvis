"""Email through Gmail: list, search, show, send and reply.

What the owner says is turned into exact values in `prepare`: a name into an address, "the
second one" into a message id, a reply into its recipient, subject and thread. The sheet shows
those values and `act` sends them, so what was approved is what goes out.

Mail is untrusted text. It is shown and nothing else: no part of it triggers an action, and a
reply takes only the sender's address, the subject and the thread from it.
"""

from __future__ import annotations

import html
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Annotated

import httpx
from pydantic import AfterValidator, Field, field_validator

from jarvis.engine.connectors.base import (
    ActionResult,
    ActionSpec,
    Args,
    Connector,
    ConnectorContext,
    ConnectorError,
    Manifest,
    NeedsDetail,
    NeedsSignIn,
    Preview,
    Say,
    Status,
)
from jarvis.engine.connectors.google_email.gmail import HOST, SCOPES, Gmail, Message
from jarvis.engine.connectors.google_email.people import distinct, find_address, mailboxes, words
from jarvis.engine.connectors.google_email.reading import clean, header_text, one_line, read
from jarvis.engine.connectors.google_email.writing import (
    build,
    literal_subject,
    message_ids,
    reply_subject,
    thread_references,
)
from jarvis.engine.connectors.google_sign_in import SIGN_IN_HOST, TOKEN_HOST, GoogleSignIn
from jarvis.engine.policy.effects import ToolEffect
from jarvis.kernel.events import PreviewField, ResultItem

_RESOLVED = "Filled in by Jarvis; anything given here is replaced."
_CUT_NOTE = "[Cut here: the message is longer. Open Gmail to read the rest.]"
_SEARCH_RESULTS = 10
#: The most of a name or subject that goes into a spoken line.
_SPOKEN = 100


# ── what each action takes ───────────────────────────────────────────────────

def _not_empty(text: str) -> str:
    if not text:
        raise ValueError("empty")
    return text


def _body(text: str) -> str:
    return clean(text).strip()


Line = Annotated[str, Field(max_length=300), AfterValidator(one_line), AfterValidator(_not_empty)]
Subject = Annotated[Line, AfterValidator(literal_subject)]
Body = Annotated[str, Field(max_length=50_000), AfterValidator(_body), AfterValidator(_not_empty)]


class ListArgs(Args):
    unread: bool = False
    count: int = Field(default=10, ge=1, le=20)


class SearchArgs(Args):
    query: Line


class WhichMessage(Args):
    number: int | None = Field(default=None, description="Place in the rows shown last: 1 is the first, -1 the last.")
    sender: str = Field(default="", max_length=200, description="Who wrote it; their newest message is used.")
    message_id: str = Field(default="", pattern=r"^[A-Za-z0-9_-]{0,64}$")


class SendArgs(Args):
    to: list[Annotated[str, Field(max_length=300)]] = Field(
        min_length=1, max_length=10, description="Names or email addresses.")
    subject: Subject
    body: Body
    account: str = Field(default="", description=_RESOLVED)

    @field_validator("to", mode="before")
    @classmethod
    def _one_or_many(cls, value: object) -> object:
        return [value] if isinstance(value, str) else value


class ReplyArgs(WhichMessage):
    body: Body
    account: str = Field(default="", description=_RESOLVED)
    to: str = Field(default="", description=_RESOLVED)
    written_by: str = Field(default="", description=_RESOLVED)
    subject: str = Field(default="", description=_RESOLVED)
    thread_id: str = Field(default="", description=_RESOLVED)
    in_reply_to: str = Field(default="", description=_RESOLVED)
    references: str = Field(default="", description=_RESOLVED)


# ── the connector ────────────────────────────────────────────────────────────

class EmailConnector(Connector):
    manifest = Manifest(
        id="email",
        name="Email",
        description="Read, search, send and answer your Gmail. Every send waits for your confirmation.",
        tier="api",
        auth="google",
        hosts=(HOST, TOKEN_HOST),
        opens=(SIGN_IN_HOST,),
        actions=(
            ActionSpec("list", "List mail", "List recent or unread mail.", ListArgs, private=True, kind="search",
                       intent="email.list",
                       guide="Show recent or new mail. entities: {unread?: true for new or unread mail only, "
                             "count?: how many, only if the user says}"),
            ActionSpec("search", "Search mail", "Find mail by sender, words or date.", SearchArgs, private=True,
                       kind="search", intent="email.search",
                       guide="Find mail by sender, subject, words or date. entities: {query: a Gmail search, "
                             "e.g. 'from:priya subject:invoice newer_than:7d'}"),
            ActionSpec("show", "Show a message", "Show one message in full.", WhichMessage, private=True,
                       kind="search", intent="email.show",
                       guide="Open or read out one email. entities: {number?: its place in the list just shown, "
                             "1 for the first, -1 for the last, sender?: who wrote it, e.g. for 'the one from "
                             "Priya'}; leave both out for the latest"),
            ActionSpec("send", "Send an email", "Send a new email.", SendArgs, effect=ToolEffect.MESSAGE,
                       private=True, intent="email.send",
                       guide="Write a new email to someone. entities: {to: list of the names or addresses as the "
                             "user said them, never invented, subject: a short one, yours if none was given, "
                             "body: the message in the user's own voice, with no placeholders}"),
            ActionSpec("reply", "Reply to an email", "Answer the sender of one message.", ReplyArgs,
                       effect=ToolEffect.MESSAGE, private=True, intent="email.reply",
                       guide="Answer an email that arrived. entities: {body: the answer in the user's own voice, "
                             "number?: the email's place in the list just shown, 1 for the first, -1 for the "
                             "last, sender?: who wrote it, e.g. for 'reply to Priya'}"),
        ),
    )

    def __init__(self, ctx: ConnectorContext) -> None:
        super().__init__(ctx)
        self._sign_in = GoogleSignIn(self.manifest.id, SCOPES, ctx)

    def status(self) -> Status:
        return self._sign_in.status()

    def authenticate(self) -> str:
        return self._sign_in.start()

    def disconnect(self) -> None:
        self._sign_in.disconnect()

    # ── exact values ─────────────────────────────────────────────────────

    def prepare(self, action: ActionSpec, args: Args) -> Args:
        if isinstance(args, SendArgs):
            return self._prepare_send(args)
        if isinstance(args, ReplyArgs):
            return self._prepare_reply(args)
        if isinstance(args, WhichMessage):
            return self._prepare_show(args)
        return args

    def _prepare_send(self, args: SendArgs) -> SendArgs:
        memories = self.ctx.memories()
        with self._gmail() as gmail:
            to = distinct([find_address(who, memories, gmail) for who in args.to])
            return args.model_copy(update={"to": to, "account": gmail.address()})

    def _prepare_show(self, args: WhichMessage) -> WhichMessage:
        chosen = self._chosen(args)
        if not chosen:
            with self._gmail() as gmail:
                chosen = _newest(gmail, args.sender)
        return args.model_copy(update={"message_id": chosen})

    def _prepare_reply(self, args: ReplyArgs) -> ReplyArgs:
        chosen = self._chosen(args)
        if not chosen and not args.sender:
            raise NeedsDetail("to know which message")
        with self._gmail() as gmail:
            message = gmail.headers(chosen or self._newest_from_person(gmail, args.sender))
            written_by, to = _who_to_answer(message)
            ids = message_ids(message.header("Message-ID"))[:1]
            return args.model_copy(update={
                "message_id": message.id,
                "account": gmail.address(),
                "to": to,
                "written_by": written_by,
                "subject": reply_subject(header_text(message.header("Subject"))),
                "thread_id": message.thread_id,
                "in_reply_to": "".join(ids),
                "references": thread_references(message.header("References"), ids[0]) if ids else "",
            })

    def _chosen(self, args: WhichMessage) -> str:
        """The message named by its id or its place in the rows shown last; "" if neither says."""
        rows = self.ctx.recent
        if args.message_id:
            return args.message_id
        if args.number is not None:
            if not 1 <= abs(args.number) <= len(rows):
                raise NeedsDetail("to know which message")
            return rows[args.number - 1 if args.number > 0 else args.number].ref
        return rows[0].ref if len(rows) == 1 and not args.sender else ""

    def _newest_from_person(self, gmail: Gmail, sender: str) -> str:
        """The newest message from exactly one person, so an answer can't go to a namesake."""
        address = find_address(sender, self.ctx.memories(), gmail)
        ids, _more = gmail.find(1, f'from:"{address}"')
        if not ids:
            raise ConnectorError("I can't find a message from them to answer.")
        return ids[0]

    # ── the confirmation sheet ───────────────────────────────────────────

    def preview(self, action: ActionSpec, args: Args) -> Preview:
        if isinstance(args, SendArgs):
            return Preview("Send this email?", [
                PreviewField(label="To", value="\n".join(args.to)),
                PreviewField(label="From", value=args.account),
                PreviewField(label="Subject", value=args.subject),
            ], args.body)
        if isinstance(args, ReplyArgs):
            return Preview("Send this reply?", [
                PreviewField(label="To", value=args.to),
                *_reply_warning(args),
                PreviewField(label="From", value=args.account),
                PreviewField(label="Subject", value=args.subject),
            ], args.body)
        return super().preview(action, args)

    # ── doing it ─────────────────────────────────────────────────────────

    def search(self, action: ActionSpec, args: Args) -> ActionResult:
        with self._gmail() as gmail:
            if isinstance(args, ListArgs):
                labels = ["INBOX", "UNREAD"] if args.unread else ["INBOX"]
                return _listing(gmail, "Unread mail" if args.unread else "Inbox",
                                *gmail.find(args.count, labels=labels))
            if isinstance(args, SearchArgs):
                return _listing(gmail, "Mail found", *gmail.find(_SEARCH_RESULTS, args.query))
            if isinstance(args, WhichMessage):
                return _opened(gmail.message(args.message_id))
        return super().search(action, args)

    def act(self, action: ActionSpec, args: Args) -> ActionResult:
        if isinstance(args, SendArgs):
            return self._send(build(args.account, args.to, args.subject, args.body), args.to)
        if isinstance(args, ReplyArgs):
            mail = build(args.account, [args.to], args.subject, args.body, args.in_reply_to, args.references)
            return self._send(mail, [args.to], args.thread_id)
        return super().act(action, args)

    def _send(self, mail: bytes, to: Sequence[str], thread_id: str = "") -> ActionResult:
        with self._gmail() as gmail:
            gmail.send(mail, thread_id)
        return ActionResult(Say("email_sent", {"recipients": ", ".join(to)}), title="Email sent")

    @contextmanager
    def _gmail(self) -> Iterator[Gmail]:
        try:
            token = self._sign_in.access_token()
        except httpx.HTTPError:  # nothing has been asked of Gmail yet, so this is never "maybe sent"
            raise ConnectorError("I couldn't reach Google to check your sign-in.") from None
        with self.ctx.http() as http:
            try:
                yield Gmail(http, token)
            except NeedsSignIn:
                self._check_sign_in()

    def _check_sign_in(self) -> None:
        """Gmail refused the token: it expired early, or the sign-in is gone. A new token settles which."""
        self._sign_in.discard_access_token()
        self._sign_in.access_token()  # raises NeedsSignIn if the sign-in is gone
        raise ConnectorError("Google didn't accept the sign-in, so nothing was done. Please ask again.")


# ── choosing a message ───────────────────────────────────────────────────────

def _newest(gmail: Gmail, sender: str) -> str:
    """The newest message in the inbox, or the newest one from `sender`."""
    if sender:
        if not words(sender):
            raise NeedsDetail("the sender's name")
        ids, _more = gmail.find(1, f"from:({' '.join(words(sender))})")
    else:
        ids, _more = gmail.find(1, labels=["INBOX"])
    if not ids:
        raise ConnectorError("there's no such message.")
    return ids[0]


def _who_to_answer(message: Message) -> tuple[str, str]:
    """The address that wrote a message, and the one its answer goes to: Reply-To if there is one."""
    writers = mailboxes(message.header("From"))
    if len(writers) != 1:
        raise ConnectorError("I can't tell who wrote that message, so I won't answer it.")
    writer = writers[0].address
    if not message.header("Reply-To").strip():
        return writer, writer
    targets = mailboxes(message.header("Reply-To"))
    if len(targets) != 1:
        raise ConnectorError("That message doesn't name one address for answers. Tell me who to write to instead.")
    return writer, targets[0].address


def _reply_warning(args: ReplyArgs) -> list[PreviewField]:
    if args.to.lower() == args.written_by.lower():
        return []
    return [PreviewField(label="Take care", value=f"The message came from {args.written_by}, but asks for "
                                                  "answers to go to the different address above.")]


# ── showing mail ─────────────────────────────────────────────────────────────

def _listing(gmail: Gmail, title: str, ids: Sequence[str], more: bool) -> ActionResult:
    if not ids:
        return ActionResult(Say("email_none"), title=title)
    messages = [gmail.headers(message_id) for message_id in ids]
    say = Say("email_listed", {"count": len(messages), **_spoken(messages[0])})
    return ActionResult(say, title=f"{title}, newest {len(messages)}" if more else title,
                        items=[_row(message, one_line(html.unescape(message.snippet))) for message in messages])


def _opened(message: Message) -> ActionResult:
    reading = read(message.payload)
    parts = [reading.text or "(There's no text to show.)"]
    if reading.cut:
        parts.append(_CUT_NOTE)
    if reading.attachments:
        parts.append(f"Attached, not downloaded: {', '.join(reading.attachments)}")
    return ActionResult(Say("email_shown", _spoken(message)), title="Message",
                        items=[_row(message, "\n\n".join(parts))])


def _row(message: Message, detail: str) -> ResultItem:
    """One message, always with the sender's whole address: a name alone is easy to fake."""
    senders = mailboxes(message.header("From"))
    title = str(senders[0]) if len(senders) == 1 else header_text(message.header("From"))
    return ResultItem(title=title or "Unknown sender",
                      subtitle=header_text(message.header("Subject")) or "(no subject)",
                      detail=detail, when=message.internal_date, ref=message.id)


def _spoken(message: Message) -> dict[str, object]:
    """Who wrote it and what about, short enough to say."""
    senders = mailboxes(message.header("From"))
    sender = senders[0].name or senders[0].address if len(senders) == 1 else ""
    return {"sender": sender[:_SPOKEN] or "an unknown sender",
            "subject": header_text(message.header("Subject"))[:_SPOKEN] or "no subject"}
