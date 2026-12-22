# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

import dataclasses
import logging
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from typing import Final

import aiosmtplib

from app import config

_SMTP_TIMEOUT: Final[int] = 30
_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


def sender_address(name: str | None, address: str) -> str:
    """`Sander Striker <board-chair@apache.org>` - the address, and who is sending from it.

    `board-chair@apache.org` is a role address: it says which office sent the mail and never
    which person, so a bare one arrives in a mailbox as an office with nobody behind it. Every
    message this tool sends from a role address already names the person in its body, and the
    header should agree with the body.

    `formataddr` rather than an f-string, which is what the reminder summary was built with. It quotes
    a name containing a comma - `"Striker, Sander" <...>`, where the plain interpolation
    produces two addresses, one of them nonsense - and RFC 2047-encodes a name that is not
    ascii, which half the roster is not.

    A missing name gives the bare address rather than an empty pair of quotes: better to say
    only the office than to say the office is held by nobody.
    """
    if not name:
        return address
    return formataddr((name, address))


BOARD_CHAIR_ADDRESS: Final[str] = "board-chair@apache.org"


NOREPLY_ADDRESS: Final[str] = "donotreply@apache.org"

_TOOL_NAME: Final[str] = "Roster Service"


def no_reply_notice(name: str = _TOOL_NAME) -> str:
    return (
        f"This is an automated message from the {name}. Nobody reads replies to this address - "
        "if something here looks wrong, please open an issue at "
        "https://github.com/apache/tooling-roster/issues."
    )


NO_REPLY_NOTICE: Final[str] = no_reply_notice()
"""The last line of a notice that leaves no reply address.

A message from `tool_sender()` states either where a reply belongs or that there is nowhere for
one to go, and this is the second. It points at the issue tracker rather than at a list, because
what a reader has to say about an automated notice is that it is wrong, and that is a report to
be kept rather than a mail to be answered.
"""


def tool_sender(name: str = _TOOL_NAME) -> str:
    """`Board Agenda Tool <donotreply@apache.org>` - for the mail nobody wrote. `name` is the service in BAT
    that sends it, where that is not the tool as a whole: the roster's notices come from the Roster Service.

    Four notices are the tool nagging somebody on a schedule: a roster check, a calendar
    running short, an agenda blocked on the secretary, and the chair told that it is. They went
    out under the sitting chair's name from `board-chair@apache.org`, which put a name on
    sentences no person composed and landed three of the four in the chair's own mailbox
    apparently self-sent.

    The program is named where the address of an office would name its holder, so the header
    still says who is speaking rather than only where it came from.

    Nothing reads a reply to this address. The one notice with a party to answer it states a
    `Delivery.reply_to` naming them; the three with none end on `NO_REPLY_NOTICE` instead, so
    that no reader is left replying into a mailbox nobody opens. See #763.
    """
    return sender_address(name, NOREPLY_ADDRESS)


@dataclasses.dataclass(frozen=True)
class Delivery:
    """Everything about sending a message other than who it is to and what it says.

    Most sends in the tool need none of this. Those that do are the secretary's - a meeting
    summary copied to the board, and a report draft carrying the headers that thread it - and
    the one automated notice with a party to answer it, which comes from an address nothing
    reads and so has to say where a reply belongs. These travel together as one named thing
    rather than as four trailing arguments every other caller has to skip past.

    `reply_to` is a field rather than an entry in `headers` because a message may carry at most
    one Reply-To, and `EmailMessage.__setitem__` raises rather than replacing when a second is
    set. One place to put it, so there is no way to state it against itself and no way to raise.
    """

    cc: str | None = None
    bcc: str | None = None
    reply_to: str | None = None
    headers: dict[str, str] | None = None


async def send_mail(sender: str, to: str, subject: str, body: str, delivery: Delivery | None = None) -> bool:
    return await send_message(compose(sender, to, subject, body, delivery))


def compose(sender: str, to: str, subject: str, body: str, delivery: Delivery | None = None) -> EmailMessage:
    """The message `send_mail` sends, for a caller that sends it otherwise."""
    delivery = delivery or Delivery()

    email = EmailMessage()
    email["From"] = sender
    email["To"] = to
    if delivery.cc is not None:
        email["Cc"] = delivery.cc
    if delivery.bcc is not None:
        email["Bcc"] = delivery.bcc
    email["Subject"] = subject
    if delivery.reply_to is not None:
        email["Reply-To"] = delivery.reply_to

    if delivery.headers is not None:
        for key, value in delivery.headers.items():
            email[key] = value

    _set_body(email, body)
    return email


def _set_body(email: EmailMessage, body: str) -> None:
    """The body as UTF-8, in quoted-printable where it is not ascii, so that a name reads as `Onofr=C3=A9`
    in the raw message rather than as eight-bit bytes or base64. The wire is seven-bit clean either way:
    aiosmtplib re-encodes for a relay without 8BITMIME. An ascii body is sent as it is written.

    A byte that is not UTF-8, kept by a `surrogateescape` read of svn text as a lone surrogate, which
    UTF-8 cannot encode, becomes U+FFFD rather than stopping the mail."""
    body = body.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
    email.set_content(body, cte=None if body.isascii() else "quoted-printable")


async def send_message(email: EmailMessage, *, partial: bool = False) -> bool:
    """Whether the message was sent. With `partial`, sent to anybody is sent: a relay that refuses some
    recipients still delivers to the rest, and a caller that would try again would send them it twice."""
    refused = await deliver(email)
    if refused is None:
        return False
    return partial or not refused


_UNENCODED: Final[frozenset[str]] = frozenset({"", "8bit", "binary"})
"""A body's transfer encoding where it is the text as written: none stated, or one that is no encoding."""


async def deliver(email: EmailMessage) -> frozenset[str] | None:
    """Send the message, and say which recipients the relay refused: none where it took it for all, and
    None where it was not sent at all. aiosmtplib raises where it refuses every one."""
    smtp_config = config.get().smtp

    if not email.is_multipart() and str(email.get("Content-Transfer-Encoding", "")).lower() in _UNENCODED:
        # Parsed from a rendered template: text nobody has encoded, whatever a header in the template
        # says. `get_content` would read it as ascii, which turns U+00E9 into U+FFFD and U+5F20 into the
        # six characters `\u5f20`.
        _set_body(email, str(email.get_payload()))

    email["Date"] = formatdate()
    # Respect a caller-supplied Message-Id (e.g. so a later reply can thread to it);
    # otherwise generate one as before.
    if "Message-Id" not in email:
        email["Message-Id"] = make_msgid()

    if config.get().base.dev_mode:
        # by its Message-Id: the subject and the addresses can name a person, and the log is read on /admin/server-log
        _LOGGER.info("[dev] not sending email %s", email["Message-Id"])
        return frozenset()

    if smtp_config is None:
        # An instance with nowhere to send mail sends none, and says so rather than claiming it
        # did. This used to default to the Foundation's own relay, so anything that had not been
        # told otherwise - a fresh checkout, the end-to-end harness, a preview - addressed real
        # mail to the real people a resolution names, and the only thing that stopped it was that
        # relay refusing a host it did not know.
        _LOGGER.warning("no SMTP is configured: not sending email %s", email["Message-Id"])
        return None

    errors, response = await aiosmtplib.send(
        email, hostname=smtp_config.host, port=smtp_config.port, timeout=_SMTP_TIMEOUT, start_tls=True
    )

    if len(errors) == 0:
        _LOGGER.info("sent email %s, response = %s", email["Message-Id"], response)
    else:
        # by count: a refused address may be somebody's who is not a committer yet
        _LOGGER.warning("sent email %s; %d recipients refused it", email["Message-Id"], len(errors))
    return frozenset(address.lower() for address in errors)
