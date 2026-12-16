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
"""What the roster's pages show of its record: every current body, grouped by kind, for the home page; one body, for
its page (`/bodies/<id>`), whose islands then ask the roster's routes for its lists and its history; and one person,
for theirs (`/people/<uid>`), whose island asks what they are on.

People are named as the directory names them, or as committee-info writes them, as the islands name them
(`GET /api/roster/named`), and by their uid where neither has a name: a page is still right without a name, and the
directory is a service of its own (`app.directory.client`). The record is read
as the routes read it, seeded from the files the first time (`feed.seed_if_needed`); a record that cannot be read -
its files or the board records feed - is `Unreadable`, which the page answers with 503 and the reason.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import TYPE_CHECKING, Final

from asfauthz.quart.service_http import RefusedError, UnavailableError

from app.directory import client as directory
from app.roster import bodies as roster_bodies
from app.roster import feed, person, store
from app.roster.record import VACANT, Kind

if TYPE_CHECKING:
    from collections.abc import Callable

    from app.roster.record import Body

_LOGGER: Final = logging.getLogger(__name__)

GROUPS: Final[tuple[tuple[Kind, str], ...]] = (
    (Kind.BOARD, "The board"),
    (Kind.EXECUTIVE_OFFICE, "Executive officers"),
    (Kind.ADDITIONAL_OFFICE, "Additional officers"),
    (Kind.BOARD_COMMITTEE, "Board committees"),
    (Kind.PRESIDENTS_COMMITTEE, "President's committees"),
    (Kind.PMC, "Project Management Committees"),
)
"""The kinds of body, in the order the home page lists them, each with the heading of its card."""

KINDS: Final[dict[Kind, str]] = {
    Kind.BOARD: "Board",
    Kind.EXECUTIVE_OFFICE: "Executive office",
    Kind.ADDITIONAL_OFFICE: "Additional office",
    Kind.BOARD_COMMITTEE: "Board committee",
    Kind.PRESIDENTS_COMMITTEE: "President's committee",
    Kind.PMC: "PMC",
}
"""A kind as a body's page says it, under its name."""


class UnreadableError(Exception):
    """The record cannot be read now: the board records feed it is seeded against, or the files, cannot be."""


@dataclasses.dataclass(frozen=True)
class Seat:
    """Who holds a body's one seat - its chair, or an office's holder - or that nobody does."""

    uid: str
    name: str | None

    @property
    def vacant(self) -> bool:
        return self.uid == VACANT


@dataclasses.dataclass(frozen=True)
class Listed:
    """A body as the home page lists it."""

    id: str
    name: str
    seat: Seat | None


@dataclasses.dataclass(frozen=True)
class Group:
    heading: str
    seat_label: str
    """What its bodies' one seat is called: an office's `Holder`, every other body's `Chair`."""
    bodies: list[Listed]


def linkable(site: str | None) -> str | None:
    """A body's site, where it is a web address a page may link to: `http` or `https`. The record takes one from
    committee-info.yaml as written, and a `javascript:` there must not become a link."""
    return site if site is not None and site.lower().startswith(("https://", "http://")) else None


@dataclasses.dataclass(frozen=True)
class Page:
    """A body as its page shows it: the facts in the header, and what the islands below are told."""

    body: Body
    kind: str
    seat_label: str
    seat: Seat | None
    reports_to: Listed | None
    circle: str
    """What the body calls its `pmc` list, as the members' island takes it (`Circle` in roster-record.ts)."""
    lists_members: bool
    """Whether the page has a card for the `pmc` list: every body's but an office's with no advisory committee."""
    lists_committers: bool

    @property
    def site(self) -> str | None:
        return linkable(self.body.site)


async def _record() -> store.Roster:
    """The record as the routes read it: seeded the first time, as `GET /api/roster/record` seeds it."""
    try:
        if not await store.is_seeded():
            async with store.LOCK:
                await feed.seed_if_needed()
        return await store.load()
    except (UnavailableError, RefusedError) as error:
        # where it was asked is the log's, not the reader's
        _LOGGER.warning("roster: the pages cannot read the record, the board records feed did not answer: %s", error)
        raise UnreadableError("the board records feed, which it reads its record against, does not answer") from error
    except roster_bodies.READING_ERRORS as error:
        _LOGGER.warning("roster: the pages cannot read the record, nor committee-info: %s", error)
        raise UnreadableError("committee-info, which it reads its record from, cannot be read") from error


async def people_named(record: store.Roster) -> dict[str, str]:
    """The name of each person the directory or the files name: the directory's first, as `GET /api/roster/named`
    has them. Where the directory cannot be asked, the files' alone."""
    written = record.layout.people() if record.layout is not None else {}
    names = {uid: person.name for uid, person in written.items() if person.name}
    try:
        names |= {uid: person.name for uid, person in (await directory.known()).items() if person.name}
    except (UnavailableError, RefusedError) as error:
        _LOGGER.warning(
            "roster: the pages name people as the files write them, the directory cannot be asked: %s", error
        )
    return names


def _seat(body: Body, names: dict[str, str]) -> Seat | None:
    uid = body.holder if body.kind.is_office else body.chair
    return None if uid is None else Seat(uid=uid, name=names.get(uid))


def _listed(body: Body, names: dict[str, str]) -> Listed:
    return Listed(id=body.id, name=body.name, seat=_seat(body, names))


async def current() -> list[Group]:
    """Every current body, by kind in `GROUPS`'s order and then by name, each with who holds its seat."""
    record = await _record()
    names = await people_named(record)
    bodies = sorted((body for body in record.bodies.values() if body.current), key=lambda body: body.name.casefold())
    return [
        Group(heading, _seat_label(kind), [_listed(body, names) for body in bodies if body.kind is kind])
        for kind, heading in GROUPS
        if any(body.kind is kind for body in bodies)
    ]


def _seat_label(kind: Kind) -> str:
    return "Holder" if kind.is_office else "Chair"


async def page(body_id: str, *, reader: str, may_run: bool) -> Page | None:
    """One body as its page shows it, ended or current; None where the record has no body of that id. An office's
    advisory committee is listed where it has one, or where `reader` may start one: its holder, or the Secretary or an
    admin (`may_run`), as the route that adds to it allows (`record._runs`)."""
    record = await _record()
    body = record.bodies.get(body_id)
    if body is None:
        return None
    names = await people_named(record)
    above = record.bodies.get(body.reports_to) if body.reports_to is not None else None
    office = body.kind.is_office
    return Page(
        body=body,
        kind=KINDS[body.kind],
        seat_label=_seat_label(body.kind),
        seat=_seat(body, names),
        reports_to=None if above is None else _listed(above, names),
        circle="advisory committee" if office else "PMC" if body.kind is Kind.PMC else "committee",
        lists_members=not office or bool(body.members()) or may_run or body.holder == reader,
        lists_committers=body.kind is Kind.PMC,
    )


@dataclasses.dataclass(frozen=True)
class Somebody:
    """A person as their page shows them: by the name the pages name them by, and where each body's page is."""

    seat: Seat
    pages: dict[str, str]
    """The page of each body the record holds, by its id, for the island to link the bodies it lists."""


async def somebody(uid: str, body_page: Callable[[str], str]) -> Somebody | None:
    """`uid` as their page shows them; None for nobody - a uid neither the record nor the directory knows, as
    `GET /api/roster/people/<uid>` answers 404. `UnreadableError` where that cannot be said: the record cannot be
    read, or the directory does not answer or refuses to say of a uid the record does not name."""
    record = await _record()
    try:
        if not await person.known(uid, record.bodies.values()):
            return None
    except person.DirectoryUnavailableError as error:
        raise UnreadableError("the directory, which says who has an account, does not answer") from error
    except person.DirectoryRefusedError as error:
        # the two services disagree about who may ask: the deployment's to fix, and not a reader's to retry
        # the uid as a repr: it is the path's, newlines too
        _LOGGER.error("roster: the directory refuses to say who %r is: %s", uid, error)
        raise UnreadableError("the directory, which says who has an account, refuses the roster") from error
    names = await people_named(record)
    return Somebody(
        seat=Seat(uid=uid, name=names.get(uid)), pages={body_id: body_page(body_id) for body_id in record.bodies}
    )
