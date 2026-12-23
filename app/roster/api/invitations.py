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

"""The roster's invitations, on a PMC's page: who its members invited, and inviting somebody else.

Kept in the roster's own database (`app.roster.invitations`), and read and changed only by the PMC's
members and the Secretary - not an admin: an invitation holds the name and address of somebody who is
not a committer yet.
"""

from __future__ import annotations

import dataclasses
import logging
from email.utils import formataddr
from typing import TYPE_CHECKING, Any, Final

import quart
import quart_schema
from asfauthz.quart import access
from asfauthz.quart.api import API
from asfauthz.quart.service_http import RefusedError

from app import read_only
from app.directory import client as directory
from app.roster import invitations, store
from app.roster.feed import seed_if_needed
from app.roster.record import Kind, private_list
from app.roster.tables import Invitation

if TYPE_CHECKING:
    from asfauthz.quart.access import Reader

    from app.roster.record import Body

_LOGGER: Final = logging.getLogger(__name__)


@dataclasses.dataclass
class Inviting:
    name: str
    email: str
    pmc: bool = False
    """Whether the PMC seat is offered as well as commit rights."""
    vote: str | None = None
    """A link to the PMC's vote."""


async def _signed(user: Reader, roster: store.Roster) -> str:
    """The name the member signs the invitation with: the directory's; where it has none, or cannot be asked,
    the name committee-info writes them with; and where that has none either, the uid."""
    try:
        person = await directory.find(user.uid)
    except directory.UnavailableError, RefusedError:
        # as a directory that does not answer: a name is no place to tell the deployment's error, which the roles'
        # reading logs where the directory refuses the roster (`app.roster.roles`)
        person = None
    if person is not None and person.name:
        return person.name
    written = roster.layout.people().get(user.uid) if roster.layout is not None else None
    return written.name if written is not None and written.name else user.uid


async def _pmc_for(body_id: str) -> tuple[Body, Reader, store.Roster]:
    """The current PMC, the reader - where they may see and make its invitations - and the roster they were
    read from; or a refusal."""
    if not await store.is_seeded():
        # the first read of the roster seeds it, as every roster route does
        async with store.LOCK:
            await seed_if_needed()
    roster = await store.load()
    body = roster.bodies.get(body_id)
    if body is None:
        quart.abort(404, description=f"the roster has no body '{body_id}'")
    user = await access.reader_or_abort()
    if not invitations.may_invite(user, body):
        quart.abort(403, description=f"only the Secretary or the PMC of {body.name} may invite to it")
    if body.kind != Kind.PMC or not body.current:
        quart.abort(409, description=f"{body.name} is not a current PMC, and invites nobody")
    return body, user, roster


def _written(invitation: Invitation) -> dict[str, Any]:
    return {
        "id": invitation.id,
        "name": invitation.name,
        "email": invitation.email,
        "pmc": invitation.pmc,
        "vote": invitation.vote,
        "by": invitation.by,
        "at": invitation.at.isoformat(),
        "state": invitation.state,
        "state_at": invitation.state_at.isoformat() if invitation.state_at else None,
        "mailed": invitation.mailed,
        "uid": invitation.uid,
    }


@API.route("/roster/record/<body_id>/invitations", methods=["GET"])
async def roster_invitations(body_id: str) -> tuple[list[dict[str, Any]], int]:
    await _pmc_for(body_id)
    return [_written(invitation) for invitation in await invitations.of_body(body_id)], 200


async def _drafted(body_id: str, data: Inviting) -> tuple[Body, Reader, Invitation, str]:
    """The PMC, the reader, the invitation as drafted, and the name the reader signs it with."""
    body, user, roster = await _pmc_for(body_id)
    vote = (data.vote or "").strip() or None
    try:
        asked = Invitation(
            id="", body_id=body.id, name=data.name, email=data.email, pmc=data.pmc, vote=vote, by=user.uid
        )
        invitation = await invitations.draft(body, asked)
    except invitations.RefusedError as ex:
        quart.abort(409, description=str(ex))
    except invitations.DirectoryUnavailableError:
        # not drafted as if nobody had the address: somebody with an account is added, not invited
        quart.abort(503, description="the directory cannot be asked now: try again")
    except invitations.DirectoryRefusedError as error:
        # the deployment's to fix, which only this line tells: BAT's client reads any 5xx as a service that does not
        # answer
        _LOGGER.error("roster: the directory refuses to say whether an address has an account: %s", error)
        quart.abort(
            503, description="the directory refuses the roster, and cannot say whether the address has an account"
        )
    return body, user, invitation, await _signed(user, roster)


@API.route("/roster/record/<body_id>/invitations/draft", methods=["POST"])
@read_only.let_through  # a preview, which keeps nothing
@quart_schema.validate_request(Inviting)
async def draft_invitation(body_id: str, data: Inviting) -> tuple[dict[str, Any], int]:
    """The mail as it would go, for the member to read before sending it. Nothing is kept."""
    body, user, invitation, signed = await _drafted(body_id, data)
    subject, text = invitations.compose(invitation, body, signed)
    return {
        "from": formataddr((signed, f"{user.uid}@apache.org")),
        "to": formataddr((invitation.name or "", invitation.email or "")),
        "cc": private_list(body.id, body.kind, body.site, body.mail),
        "subject": subject,
        "text": text,
    }, 200


@API.route("/roster/record/<body_id>/invitations", methods=["POST"])
@quart_schema.validate_request(Inviting)
async def invite(body_id: str, data: Inviting) -> tuple[dict[str, Any], int]:
    """Send the invitation and keep it. With no mail server it is kept and not sent - `mailed` says so, and
    `text` is what the member sends themselves."""
    body, _user, invitation, signed = await _drafted(body_id, data)
    try:
        kept = await invitations.invite(invitation, body, signed)
    except invitations.RefusedError as ex:
        quart.abort(409, description=str(ex))
    except invitations.NotSentError as ex:
        quart.abort(503, description=f"{ex}, so nothing was kept: try again")
    _subject, text = invitations.compose(kept, body, signed)
    return _written(kept) | {"text": text}, 200


@API.route("/roster/record/<body_id>/invitations/<invitation_id>/withdraw", methods=["POST"])
async def withdraw_invitation(body_id: str, invitation_id: str) -> tuple[dict[str, Any], int]:
    await _pmc_for(body_id)
    try:
        withdrawn = await invitations.withdraw(invitation_id, body_id)
    except LookupError as ex:
        quart.abort(404, description=str(ex))
    except invitations.RefusedError as ex:
        quart.abort(409, description=str(ex))
    return _written(withdrawn), 200
