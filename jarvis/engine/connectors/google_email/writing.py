"""Building the message that goes out, with Python's own email package.

Recipients are bare addresses, so a display name can't carry anything into a header.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import EmailPolicy, compat32

_MESSAGE_ID = re.compile(r"<[!-;=?-~]{3,250}>")
#: Mail clients keep long threads together with far fewer ids than this.
_MAX_REFERENCES = 20
_REPLY_PREFIX = re.compile(r"^(?:\s*re\s*:)+\s*", re.IGNORECASE)


class _ExactPolicy(EmailPolicy):
    """The strict modern policy, with the older policy's line folding for free text and ids.

    The modern folding turns message ids over 78 characters (Outlook's always are) into
    encoded words, which breaks the thread, and can add or lose a space in a long subject.
    """

    def fold_binary(self, name: str, value: str) -> bytes:
        if name.lower() in ("subject", "in-reply-to", "references"):
            return compat32.clone(linesep=self.linesep).fold_binary(name, str(value))
        return super().fold_binary(name, value)


_POLICY = _ExactPolicy(linesep="\r\n", cte_type="7bit")


def build(sender: str, to: Sequence[str], subject: str, body: str,
          in_reply_to: str = "", references: str = "") -> bytes:
    """The finished message, exactly as Gmail will send it."""
    mail = EmailMessage(policy=_POLICY)
    mail["From"] = Address(addr_spec=sender)
    mail["To"] = [Address(addr_spec=address) for address in to]
    mail["Subject"] = subject
    if in_reply_to:
        mail["In-Reply-To"] = in_reply_to
        mail["References"] = references
    mail.set_content(body)
    return mail.as_bytes()


def literal_subject(subject: str) -> str:
    """The subject without "=?", which mail readers take for the start of encoded text.

    Otherwise the sheet could show one subject and the reader another.
    """
    return subject.replace("=?", "= ?")


def reply_subject(subject: str) -> str:
    """The subject with exactly one "Re:"."""
    return literal_subject(f"Re: {_REPLY_PREFIX.sub('', subject)}".strip())


def message_ids(header: str) -> list[str]:
    """The well-formed message ids in a header; anything else in it is dropped."""
    return _MESSAGE_ID.findall(header)


def thread_references(references: str, message_id: str) -> str:
    """The References header of a reply to `message_id`."""
    earlier = [known for known in message_ids(references) if known != message_id]
    return " ".join([*earlier, message_id][-_MAX_REFERENCES:])
