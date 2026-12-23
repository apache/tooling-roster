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

"""Inviting somebody a PMC voted in, who has no account yet - the roster's, kept in its own database
(`app.roster.database`), apart from BAT's.

A PMC member invites them; the roster mails the invitation to them from that member, the PMC's private
list copied, worded as Whimsy's ICLA app words it (www/project/icla/views/actions/validate.json.rb).
What happens next arrives as events (docs/people-events.md): Secretary records filed the ICLA, Infra
made the account. Nothing sends those yet; `on_event` takes them when something does.
"""

from __future__ import annotations

import datetime
import json
import logging
import pathlib
import re
import secrets
from email.utils import formataddr
from typing import TYPE_CHECKING, Any, Final, Protocol

import jsonschema
import sqlmodel
from asfauthz.quart import service_http
from asfauthz.quart.service_http import UnavailableError
from asfauthz.roles import Role
from sqlmodel import col

from app import config, mail, read_only
from app.loop_lock import LoopLock
from app.roster import database
from app.roster.record import Kind, private_list
from app.roster.tables import Invitation

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.roster.record import Body

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

OPEN: Final[frozenset[str]] = frozenset({"invited", "icla-filed", "account-requested"})
"""The states an invitation is still going somewhere from. Only `invited` is withdrawn: once the ICLA is
filed the candidate has accepted, and what follows is the account."""

# one address and nothing else: a comma, brackets or quotes would make a header of several
_RE_EMAIL: Final[re.Pattern[str]] = re.compile(r"^[^@\s,;:<>()\[\]\"]+@[^@\s,;:<>()\[\]\"]+\.[^@\s,;:<>()\[\]\"]+$")
_LONGEST: Final[int] = 200
_LONGEST_VOTE: Final[int] = 500
_EVENTS: Final[pathlib.Path] = pathlib.Path(__file__).parent.parent.parent / "schema" / "events"


class RefusedError(ValueError):
    """An invitation that is not to be made, or not to be changed, and why."""


class NotSentError(RuntimeError):
    """The mail server refused the invitation, so it was not kept."""


class DirectoryUnavailableError(UnavailableError):
    """The directory cannot be asked whether the address has an account: its own error, so that the route says
    so of the directory and of nothing else that does not answer."""


class DirectoryRefusedError(Exception):
    """The directory refuses to say whether the address has an account - it does not take the roster's JWT, say. Not
    a `DirectoryUnavailableError`: no retry puts it right, only the deployment."""


class Inviter(Protocol):
    """Who asks to send an invitation: all `may_invite` reads of them. BAT's signed-in user is one."""

    @property
    def uid(self) -> str: ...

    def can_assume_role(self, role: Role) -> bool: ...


def may_invite(user: Inviter, body: Body) -> bool:
    """The Secretary or anybody on a PMC - not an admin, as for adding a committer: an invitation holds the
    name and address of somebody who is not a committer yet, and Admin is the Tooling PMC and infra root,
    who keep BAT running. Whether the PMC is current is the route's to say."""
    if user.can_assume_role(Role.SECRETARY):
        return True
    return body.kind == Kind.PMC and (user.uid == body.chair or user.uid in body.members())


async def _account_with(email: str) -> str | None:
    """The uid of an account that has this address, where the directory knows of one. Raises
    `DirectoryUnavailableError` where the directory cannot be asked, and `DirectoryRefusedError` where it refuses:
    nobody can then be said to have no account."""
    from app.directory import client as directory

    try:
        accounts = await directory.known()
    except directory.UnavailableError as error:
        raise DirectoryUnavailableError(str(error)) from error
    except service_http.RefusedError as error:
        raise DirectoryRefusedError(str(error)) from error
    wanted = email.lower()
    return next((uid for uid, person in accounts.items() if wanted in (m.lower() for m in person.mail)), None)


def compose(invitation: Invitation, body: Body, inviter: str) -> tuple[str, str]:
    """The subject and the text of the mail, as Whimsy's ICLA app words an invitation to a committer -
    and to the PMC, where the seat is offered too - less the link to its form, which is Secretary
    records' to offer. `inviter` is the name the member signs with."""
    project = f"Apache {body.name}"
    to_the_pmc = " and a member of its PMC" if invitation.pmc else ""
    pmc = (
        f"You are also invited to become a member of the {project} PMC.\n"
        "Being a PMC member enables you to help guide the direction of the project.\n"
        "You can read more about what the expectations are for PMC members here:\n"
        "https://www.apache.org/dev/pmc.html#audience\n\n"
        if invitation.pmc
        else ""
    )
    text = (
        f"Dear {invitation.name},\n\n"
        f"Congratulations! The {project} PMC hereby offers you committer privileges\n"
        f"to the {project} project.\n\n"
        "You can read more about what the expectations are for committers here:\n"
        "https://www.apache.org/dev/committers.html#committer-responsibilities\n\n"
        "These privileges are offered on the understanding that you'll use them\n"
        "reasonably and with common sense. We like to work on trust rather than\n"
        "unnecessary constraints.\n\n"
        "Being a committer enables you to more easily make changes without needing to\n"
        "go through the patch submission process.\n\n"
        "Being a committer does not require you to participate any more than you already\n"
        "do, but it does tend to make one even more committed. You will probably find\n"
        "that you spend more time here.\n\n"
        f"{pmc}"
        "Of course, you can decline and instead remain as a contributor, participating\n"
        "as you do now.\n\n"
        "This personal invitation is a chance for you to accept or decline in private.\n"
        "Either way, please let us know in reply to the private@ address only.\n\n"
        "If you accept, the next step is an Individual Contributor License Agreement:\n"
        f"see https://www.apache.org/licenses/ for how to file one. Please name the {project}\n"
        "project on it, and the account name you would like.\n\n"
        f"Regards,\n{inviter}\nOn behalf of the {project} project\n"
    )
    return f"Invitation to become a committer of {project}{to_the_pmc}", text


def _checked(name: str, email: str, vote: str | None) -> tuple[str, str]:
    name, email = name.strip(), email.strip()
    # printable only: a line break would write paragraphs of its own into a mail signed by a member
    if not name or len(name) > _LONGEST or not name.isprintable():
        raise RefusedError("give the name they are known by, on one line")
    if len(email) > _LONGEST or not _RE_EMAIL.match(email):
        raise RefusedError(f"'{email}' is not one address to send an invitation to")
    if vote is not None and (len(vote) > _LONGEST_VOTE or not vote.startswith("https://") or not vote.isprintable()):
        raise RefusedError("the vote link is not a web address: give it as https://lists.apache.org/thread/...")
    return name, email


async def draft(body: Body, asked: Invitation) -> Invitation:
    """The invitation as it would be sent, checked and not kept: for the member to read before it goes.
    Raises `DirectoryUnavailableError` or `DirectoryRefusedError` where the directory cannot say whether the address
    has an account."""
    name, email = _checked(asked.name or "", asked.email or "", asked.vote)
    if (uid := await _account_with(email)) is not None:
        raise RefusedError(f"{email} is the address of {uid}, who has an account: add them as a committer")
    await _refuse_a_second(body, email)
    return Invitation(
        id=f"inv-{secrets.token_hex(8)}",
        body_id=body.id,
        name=name,
        email=email,
        pmc=asked.pmc,
        vote=asked.vote,
        by=asked.by,
    )


async def _refuse_a_second(body: Body, email: str) -> None:
    async with database.session() as session:
        open_already = (
            await session.execute(
                sqlmodel.select(Invitation).where(
                    col(Invitation.body_id) == body.id,
                    sqlmodel.func.lower(Invitation.email) == email.lower(),
                    col(Invitation.state).in_(OPEN),
                )
            )
        ).first()
    if open_already is not None:
        raise RefusedError(f"{email} has an open invitation to {body.name} already")


def _can_send() -> bool:
    return config.get().smtp is not None or config.get().base.dev_mode


INVITING: Final = LoopLock()
"""One invitation at a time: two members inviting one candidate at once would otherwise both send. The read-only
switch waits for it too (`app.admin.banner_page`)."""


async def _send(invitation: Invitation, body: Body, inviter: str) -> None:
    """Mail it to the candidate, from the member, the private list copied. Not sent unless the candidate
    had it: a relay that took it only for the private list has told the PMC of a mail nobody received."""
    subject, text = compose(invitation, body, inviter)
    to = private_list(body.id, body.kind, body.site, body.mail)
    sender = formataddr((inviter, f"{invitation.by}@apache.org"))
    to_them = formataddr((invitation.name or "", invitation.email or ""))
    try:
        refused = await mail.deliver(mail.compose(sender, to_them, subject, text, mail.Delivery(cc=to)))
    except Exception as ex:
        # its text may carry the address: the reason is logged by kind, and the route says try again
        _LOGGER.warning("roster: invitation %s was not sent: %s", invitation.id, type(ex).__name__)
        raise NotSentError("the mail server did not take the invitation") from None
    if refused is None or (invitation.email or "").lower() in refused:
        raise NotSentError("the mail server did not take the invitation")


async def invite(invitation: Invitation, body: Body, inviter: str) -> Invitation:
    """Send the invitation from the member who made it, the private list copied, and keep it. With no mail
    server it is kept and not sent, for the member to send; a mail server that refuses it keeps nothing."""
    async with INVITING:
        # once, before the mail and the row: a mail that went is kept, whatever the switch says since
        await read_only.refuse_to_write()
        await _refuse_a_second(body, invitation.email or "")
        if _can_send():
            await _send(invitation, body, inviter)
            invitation.mailed = True
        async with database.session() as session:
            session.add(invitation)
            await session.commit()
    # by its id: a log line is no place for the address of somebody who is not a committer
    _LOGGER.info("roster: %s invited somebody to %s (%s)", invitation.by, body.id, invitation.id)
    return invitation


async def of_body(body_id: str) -> Sequence[Invitation]:
    """Every invitation to one body, newest first."""
    async with database.session() as session:
        statement = sqlmodel.select(Invitation).where(col(Invitation.body_id) == body_id)
        return (await session.execute(statement.order_by(col(Invitation.at).desc()))).scalars().all()


_ERASED_ON: Final[frozenset[str]] = frozenset({"withdrawn", "icla-filed"})
"""Where the candidate's name and address go: accepted, the ICLA is Secretary records' to keep; withdrawn,
there is nothing left to send them."""


async def _moved(invitation_id: str, state: str, *, uid: str | None = None) -> Invitation:
    await read_only.refuse_to_write()
    async with database.session() as session:
        invitation = await session.get(Invitation, invitation_id)
        if invitation is None:
            raise LookupError(f"there is no invitation {invitation_id}")
        invitation.state, invitation.state_at = state, datetime.datetime.now(datetime.UTC)
        invitation.uid = uid or invitation.uid
        if state in _ERASED_ON:
            invitation.name, invitation.email = None, None
        await session.commit()
        await session.refresh(invitation)
        return invitation


async def withdraw(invitation_id: str, body_id: str) -> Invitation:
    async with database.session() as session:
        invitation = await session.get(Invitation, invitation_id)
    if invitation is None or invitation.body_id != body_id:
        raise LookupError(f"there is no invitation {invitation_id} to this body")
    if invitation.state != "invited":
        raise RefusedError(f"the invitation is {invitation.state}, and is not withdrawn once accepted or ended")
    return await _moved(invitation_id, "withdrawn")


# --- what happens next, as the other services say ------------------------------------------------


_TYPES: Final[dict[str, tuple[str, str]]] = {
    "org.apache.secretary-records.icla-filed": ("secretary-records", "icla-filed-1.json"),
    "org.apache.infra.account-created": ("infra", "account-created-1.json"),
}
"""Each event this acts on, with the service that alone sends it and the schema its data follows."""


def _schema(name: str) -> dict[str, Any]:
    return json.loads((_EVENTS / name).read_text(encoding="utf-8"))


def _refusal(event: dict[str, Any]) -> str | None:
    """Why an event is not one to act on, where it is not: its envelope, who sent it, or its data."""
    errors = list(jsonschema.Draft202012Validator(_schema("envelope-1.json")).iter_errors(event))
    if errors:
        return errors[0].message
    if event["type"] not in _TYPES:
        return None
    source, name = _TYPES[event["type"]]
    if event["source"] != source:
        return f"{event['type']} is sent by {source}, not {event['source']}"
    if str(event["dataschema"]).rsplit("/", 1)[1] != name:
        return f"{event['type']} carries data of {name}"
    errors = list(jsonschema.Draft202012Validator(_schema(name)).iter_errors(event["data"]))
    return errors[0].message if errors else None


async def _invited_for(data: dict[str, Any]) -> Invitation | None:
    """The invitation an ICLA answers, still waiting for it: the one it names, or the newest sent to its
    address - to the PMC it names, where it names one."""
    project = data.get("project")
    async with database.session() as session:
        if "invitation" in data:
            invitation = await session.get(Invitation, data["invitation"])
            if invitation is None or invitation.state != "invited":
                return None
            return invitation if project is None or invitation.body_id == project else None
        statement = sqlmodel.select(Invitation).where(
            sqlmodel.func.lower(Invitation.email) == str(data["email"]).lower(), col(Invitation.state) == "invited"
        )
        if project is not None:
            statement = statement.where(col(Invitation.body_id) == project)
        return (await session.execute(statement.order_by(col(Invitation.at).desc()))).scalars().first()


async def on_event(event: dict[str, Any]) -> str:
    """Move an invitation on by what another service says happened, and say what was done. Each moves an
    invitation from one state only, so an event delivered twice moves nothing the second time."""
    if (refused := _refusal(event)) is not None:
        return f"refused: {refused}"
    data = event["data"]
    if event["type"] == "org.apache.secretary-records.icla-filed":
        invitation = await _invited_for(data)
        if invitation is None:
            return "no invitation waits for this ICLA"
        await _moved(invitation.id, "icla-filed", uid=data.get("preferred_uid"))
        return f"{invitation.id}: ICLA filed"
    if event["type"] == "org.apache.infra.account-created":
        # by the uid asked for: the roster sends no account-requested yet, whose id `request` would name
        async with database.session() as session:
            statement = sqlmodel.select(Invitation).where(
                col(Invitation.uid) == data["uid"], col(Invitation.state).in_(("icla-filed", "account-requested"))
            )
            invitation = (await session.execute(statement)).scalars().first()
        if invitation is None:
            return "no accepted invitation for this account"
        await _moved(invitation.id, "account-created", uid=data["uid"])
        return f"{invitation.id}: account created"
    return f"not one this acts on: {event['type']}"
