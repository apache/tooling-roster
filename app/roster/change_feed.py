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

"""The roster's own feed: what changed in it, for whatever acts on the Foundation's people.

Every change the roster makes - from the board records feed, the write API, an import, or reading the
files back - is saved through `store.save`, which compares each body as it was with what it is now and
logs what changed (`RosterChange`): a body established, ended or renamed, who chairs or holds it,
who joined or left it as a member or a committer. The directory service carries those into LDAP.

The log is the feed and its ids the cursor. The notification says only that it moved: on the
`roster` topic where `pubsub.publish_url` is set, and otherwise in-process.
"""

from __future__ import annotations

import logging
import posixpath
from typing import TYPE_CHECKING, Any, Final

import aiohttp
import quart

from app import config, pubsub
from app.actions.board_record_client import DIRECTOR_SEATS, RESIGNED, SEATING
from app.roster.record import BOARD, BOARD_NAME, Kind, What
from app.roster.tables import RosterChange

if TYPE_CHECKING:
    from app.config import PubSubConfig
    from app.roster.record import Body, Membership

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

TOPIC: Final[str] = "roster"

_NOTIFY_TIMEOUT: Final = aiohttp.ClientTimeout(total=10)

WOKEN: Final[dict[str, pubsub.CatchUp]] = {}
"""The consumers inside BAT that `announce` wakes in-process, by name, in the order they were
registered (`wake_on_change`)."""


def _current(memberships: list[Membership] | None) -> list[str]:
    return [m.uid for m in memberships or [] if m.current]


def _row(body: Body, what: What, uid: str | None = None, detail: str | None = None) -> RosterChange:
    return RosterChange(
        body_id=body.id, body_kind=str(body.kind), body_name=body.name, change=str(what), uid=uid, detail=detail
    )


def _membership(body: Body, before: list[str], after: list[str], joined: What, left: What) -> list[RosterChange]:
    return [_row(body, left, uid) for uid in before if uid not in after] + [
        _row(body, joined, uid) for uid in after if uid not in before
    ]


def between(old: Body | None, new: Body) -> list[RosterChange]:
    """What changed in one body, as its consumers act on it. `old` is None for a body the roster did
    not have, and for a renamed one is the body under the id it had.

    Committers the record does not track - None, which the files never carry - are not a body with
    none: read as one, every committer would be said to have left."""
    rows: list[RosterChange] = []
    if old is None:
        rows.append(_row(new, What.ESTABLISHED))
    elif old.id != new.id:
        rows.append(_row(new, What.RENAMED, detail=old.id))
    if old is not None and old.current and not new.current:
        rows.append(_row(new, What.ENDED, detail=new.merged_into))
    elif old is not None and old.kind == Kind.PMC and new.kind.is_office:
        # a PMC that became an office ended as a PMC: said in its own kind, which is what the directory
        # acts on - the chair it had leaves cn=pmc-chairs
        rows.append(_row(old, What.ENDED))
    if new.chair != (old.chair if old else None):
        rows.append(_row(new, What.CHAIR, new.chair))
    if new.holder != (old.holder if old else None):
        rows.append(_row(new, What.HOLDER, new.holder))
    rows += _membership(new, _current(old.pmc if old else []), _current(new.pmc), What.JOINED, What.LEFT)
    if new.committers is not None:
        before = _current(old.committers if old else [])
        rows += _membership(new, before, _current(new.committers), What.COMMITTER_JOINED, What.COMMITTER_LEFT)
    return rows


def changes(
    previous: dict[str, Body], now: dict[str, Body], touched: set[str], removed: set[str]
) -> list[RosterChange]:
    """What changed in the bodies a save touched, against the roster as it stood before it - a body
    renamed onto a new id compared with itself under the id it left, and a current body gone from the
    files without a rename as ended."""
    rows: list[RosterChange] = []
    renamed: set[str] = set()
    for body_id in sorted(touched):
        new = now[body_id]
        old = previous.get(body_id)
        if old is None and new.former and new.former[-1].id in removed:
            renamed.add(new.former[-1].id)
            old = previous.get(new.former[-1].id)
        rows += between(old, new)
    for body_id in sorted(removed - renamed):
        gone = previous.get(body_id)
        if gone is not None and gone.current:
            rows.append(_row(gone, What.ENDED))
    return rows


def board_seats(document: dict[str, Any]) -> list[RosterChange]:
    """A meeting's seats on the board, filled and left, where the record has no board to hold them -
    committee-info.txt without its directors table. Said all the same, so cn=board still follows."""
    rows: list[RosterChange] = []
    for appointment in document.get("appointments", []):
        uid, verb = appointment.get("person"), appointment.get("verb")
        if appointment.get("office") != DIRECTOR_SEATS or uid is None:
            continue
        what = What.JOINED if verb in SEATING else What.LEFT if verb == RESIGNED else None
        if what is not None:
            rows.append(
                RosterChange(body_id=BOARD, body_kind=str(Kind.BOARD), body_name=BOARD_NAME, change=str(what), uid=uid)
            )
    return rows


def wake_on_change(consumer: str, catch_up: pubsub.CatchUp) -> None:
    """Have `announce` call `catch_up` for `consumer`, a consumer inside BAT, while it announces nothing on
    the topic. `app.webapp` registers the directory service and the roster's notices at startup, so that the
    roster names no other service. Registering a name again replaces what it held, rather than waking that
    consumer twice: an app is made more than once in one process, once per test."""
    WOKEN[consumer] = catch_up


async def announce() -> None:
    """Say that the feed moved: on the topic once BAT may publish to it, and in-process until then, where
    the consumers are the ones registered inside BAT (`wake_on_change`)."""
    server = config.get().pubsub
    if server is None or server.publish_url is None:
        for catch_up in list(WOKEN.values()):
            if quart.has_app_context():
                # not awaited: whoever changed the roster has nothing to wait for, and holds its lock
                quart.current_app.add_background_task(catch_up)
            else:
                await catch_up()
        return

    try:
        async with (
            aiohttp.ClientSession(timeout=_NOTIFY_TIMEOUT) as session,
            session.post(
                posixpath.join(server.publish_url, TOPIC),
                json={},
                auth=aiohttp.BasicAuth(server.user, server.passwd),
            ) as response,
        ):
            response.raise_for_status()
    except Exception:
        # the log has the changes, and a consumer catches up on them at its next run
        _LOGGER.exception("roster: could not announce its changes")


def listener(consumer: str, catch_up: pubsub.CatchUp, server: PubSubConfig) -> pubsub.PubSubListener:
    """A consumer's own subscription to the roster's topic: an announcement, or a gap in the stream, is a
    catch-up from the log."""
    return pubsub.PubSubListener(consumer, server, TOPIC, None, catch_up)


def describe(change: RosterChange) -> str:
    """One change in a few words, for the server status page."""
    who: dict[str, Any] = {"uid": change.uid or "nobody", "detail": change.detail}
    return {
        What.RENAMED: "renamed from {detail}",
        What.CHAIR: "chaired by {uid}",
        What.HOLDER: "held by {uid}",
        What.JOINED: "{uid} joined",
        What.LEFT: "{uid} left",
        What.COMMITTER_JOINED: "{uid} became a committer",
        What.COMMITTER_LEFT: "{uid} stopped being a committer",
    }.get(What(change.change), change.change).format(**who)
