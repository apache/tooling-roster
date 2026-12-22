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

"""Telling people, by mail, of a change the roster made: the roster's notices.

- A committer added to a PMC, taken off it, or leaving it of their own accord: its private list is
  told, with the person copied and root@ blind-copied, as Whimsy's roster tool tells it of a change made there
  (www/roster/views/actions/committee.json.rb). Nobody else tells it of a change made here: Whimsy hears
  only of its own.
- A PMC member added or dropped: a [NOTICE] to board@ and the PMC's private list, worded as Whimsy's
  tools/pubsub-ci-email.rb words it - while `roster.board_notices` is on. Off, Whimsy sends it, from the
  commit of committee-info.txt the change makes.

A consumer of the roster's changes (`change_feed`), as the directory is, with a place of its own in
them: a notice the mail server refused stops it there, and the next catch-up tries it again.
"""

from __future__ import annotations

import dataclasses
import logging
from email.utils import formataddr
from typing import TYPE_CHECKING, Final

from asfauthz.quart.service_http import RefusedError
from asfauthz.service_identity import ROSTER, acting_as

from app import config, mail, read_only, slugs
from app.loop_lock import LoopLock
from app.roster import service, store
from app.roster.change_feed import What
from app.roster.record import Kind, private_list

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.roster.record import Body
    from app.roster.tables import RosterChange

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

CONSUMER: Final[str] = "notices"
"""This consumer's place in the roster's changes, which migration 0039 started at the newest of them."""

BOARD_ADDRESS: Final[str] = "board@apache.org"
ROOT_ADDRESS: Final[str] = "root@apache.org"

SERVICE_NAME: Final[str] = "Roster Service"
"""Who a notice nobody made through BAT comes from: the service it is the side effect of."""

LOCK: Final = LoopLock()
"""Held while a catch-up sends notices: the read-only switch waits for it (`app.admin.banner_page`)."""


@dataclasses.dataclass(frozen=True)
class Notice:
    sender: str
    to: str
    subject: str
    body: str
    delivery: mail.Delivery


@read_only.held
@acting_as(ROSTER)
async def catch_up() -> None:
    """Send the notice for every change the roster made since this consumer's place, in order. Not while the roster
    is read-only, and one the switch meets half way stops before the next notice, its place saved after the last
    one sent: a notice sent and not saved would be sent again."""
    async with LOCK:
        cursor = await service.get_change_cursor(CONSUMER)
        changes = await service.get_roster_changes(after=cursor.applied_through)
        if not changes:
            return
        bodies = (await store.load()).bodies
        # a PMC established with its members is one decision, which the board made: its founders are not
        # noticed to it one by one, as Whimsy notices none of them either
        founded: set[tuple[str, str | None, str | None]] = set()
        for change in changes:
            if change.change == What.ESTABLISHED:
                founded.add(_save_of(change))
            founding = change.change in (What.JOINED, What.LEFT) and _save_of(change) in founded
            await read_only.refuse_to_write()
            failure = None if founding else await _sent(change, bodies)
            if failure is not None:
                cursor.stopped_at, cursor.detail = change.id, failure
                await service.save_change_cursor(cursor)
                _LOGGER.warning("notices: stopped at roster change %s: %s", change.id, failure)
                return
            cursor.applied_through, cursor.stopped_at, cursor.detail = change.id or 0, None, None
            await service.save_change_cursor(cursor)


def _save_of(change: RosterChange) -> tuple[str, str | None, str | None]:
    """The rows one save logged share their body's id and where they came from."""
    return change.body_id, change.source, change.publication


def _body_for(bodies: Mapping[str, Body], body_id: str) -> Body | None:
    """The body a change was logged for, under the id it has now: renamed since, it went on under another."""
    return bodies.get(body_id) or next((b for b in bodies.values() if any(f.id == body_id for f in b.former)), None)


async def _sent(change: RosterChange, bodies: Mapping[str, Body]) -> str | None:
    """Why the notice of this change was not sent, or None where it was - or where there is none to send,
    or nowhere to send it."""
    try:
        notice = await notice_of(change, _body_for(bodies, change.body_id))
    except Exception as ex:
        _LOGGER.exception("notices: roster change %s could not be put into words", change.id)
        return f"{type(ex).__name__}: {ex}"
    if notice is None:
        return None
    if config.get().smtp is None and not config.get().base.dev_mode:
        # nowhere to send it: an instance without mail tells nobody, and does not keep it for later
        _LOGGER.warning("notices: no SMTP is configured: not sending '%s' to %s", notice.subject, notice.to)
        return None
    try:
        # a relay that took it for some of its recipients has delivered it: sent again, they have it twice
        email = mail.compose(notice.sender, notice.to, notice.subject, notice.body, notice.delivery)
        sent = await mail.send_message(email, partial=True)
    except Exception as ex:
        _LOGGER.exception("notices: roster change %s was not sent", change.id)
        return f"{type(ex).__name__}: {ex}"
    return None if sent else f"the mail server did not take '{notice.subject}'"


async def notice_of(change: RosterChange, body: Body | None) -> Notice | None:
    """The mail that tells of one change, or None where this one is told to nobody."""
    if body is None or body.kind != Kind.PMC or change.uid is None:
        return None
    to = private_list(body.id, body.kind, body.site, body.mail)
    if to is None:
        _LOGGER.error(
            "notices: %s has no private list this knows of, so roster change %s is told to nobody", body.name, change.id
        )
        return None
    what = What(change.change)
    if what in (What.COMMITTER_JOINED, What.COMMITTER_LEFT):
        return await _committer(change, body, to, joined=what == What.COMMITTER_JOINED)
    if what in (What.JOINED, What.LEFT) and config.get().roster.board_notices:
        return await _member(change, body, to, joined=what == What.JOINED)
    return None


async def _name(uid: str) -> str:
    """The name the directory has for an account, or its uid where it has none or cannot be asked."""
    from app.directory import client as directory

    try:
        person = await directory.find(uid)
    except directory.UnavailableError, RefusedError:
        # as a directory that does not answer: a name is no place to tell the deployment's error, which the roles'
        # reading logs where the directory refuses the roster (`app.roster.roles`)
        return uid
    return person.name if person is not None and person.name else uid


async def _by(change: RosterChange) -> str:
    """Who made the change, in words."""
    if change.source == "api" and change.by:
        return f"{await _name(change.by)} ({change.by})"
    if change.source == "feed" and change.publication:
        return f"the board, by resolution at its meeting of {change.publication.split('/')[0]}"
    if change.source == "seed":
        return "an edit to committee-info.txt made round the roster"
    return "the roster"


async def _from(change: RosterChange) -> tuple[str, str]:
    """Who the notice comes from, and how it ends. A change somebody made through BAT comes from them, as
    Whimsy sends one made there: a reply reaches them, and a private list, which overrides a Reply-To,
    leaves it so. One that is the side effect of another process - a board decision carried out, an edit
    read back - comes from the Roster Service, and says nobody reads a reply."""
    if change.source == "api" and change.by:
        return formataddr((await _name(change.by), f"{change.by}@apache.org")), ""
    return mail.tool_sender(SERVICE_NAME), f"\n{mail.no_reply_notice(SERVICE_NAME)}\n"


def _page(body: Body) -> str:
    """The committee's page, which is keyed by its name rather than by the yaml's id."""
    return f"{(config.get().agenda.public_url or '').rstrip('/')}/committees/{slugs.slugify_committee(body.name)}"


async def _committer(change: RosterChange, body: Body, to: str, *, joined: bool) -> Notice:
    from app.directory import client as directory

    uid = change.uid or ""
    name = await _name(uid)
    # a committer who went themselves left: "removed from ... by" them would read as somebody's act on them
    if not joined and change.source == "api" and change.by == uid:
        action, said = "left", f"left the committers of {body.name}"
    else:
        action = "added to" if joined else "removed from"
        said = f"was {action} the committers of {body.name} by {await _by(change)}"
    vote = f"\nThe vote:\n\n  {change.vote}\n" if change.vote else ""
    sender, ending = await _from(change)
    delivery = mail.Delivery(
        cc=formataddr((name, f"{uid}@apache.org")),
        bcc=ROOT_ADDRESS,
        # what root@'s mail filters sort on, as Whimsy sets it
        headers={"X-For-Root": "yes"},
    )
    body_text = (
        f"{name} ({uid}) {said}.\n"
        f"{vote}\n"
        f"Current roster can be found at:\n\n  {_page(body)}\n\n"
        f"LDAP details:\n\n  uid={uid},ou=people,dc=apache,dc=org\n  {directory.project_dns(body)[0]};attr=member\n"
        f"{ending}"
    )
    subject = f"{name} {action} {body.name} committers list"
    return Notice(sender=sender, to=to, subject=subject, body=body_text, delivery=delivery)


async def _member(change: RosterChange, body: Body, to: str, *, joined: bool) -> Notice:
    uid = change.uid or ""
    name = await _name(uid)
    action = "added to" if joined else "dropped from"
    sender, ending = await _from(change)
    body_text = (
        f"On {change.at:%Y-%m-%d} {name} ({uid}) was {action} the\n"
        f"{body.name} PMC by {await _by(change)}.\n\n"
        f"Links for convenience:\n"
        f"{_page(body)}\n"
        f"https://lists.apache.org/list?{to}\n\n"
        # as Whimsy ends it, or where nobody made the change, with nobody to reply to
        f"{ending.strip() or f'This is an automated email generated by the {SERVICE_NAME}.'}\n"
    )
    return Notice(
        sender=sender,
        to=f"{BOARD_ADDRESS}, {to}",
        subject=f"[NOTICE] {name} ({uid}) {action} {body.name}",
        body=body_text,
        delivery=mail.Delivery(),
    )
