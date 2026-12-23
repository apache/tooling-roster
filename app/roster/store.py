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

"""The roster record at rest: every body's document, the layout that renders them, and every change.

Loaded whole and saved by the body. The whole Foundation is a few hundred documents, and every change
that matters - a rename, a merge - touches more than one of them, so reading them all is both cheaper
and simpler than working out which ones a change will need.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Final

from app import read_only
from app.loop_lock import LoopLock
from app.roster import change_feed, committee_info, readback, service
from app.roster.changes import drop_unheld_lines, follow_rename
from app.roster.layout import Layout
from app.roster.record import BOARD, Body, Membership
from app.roster.tables import RosterBody, RosterChange, RosterEvent, RosterLayout

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml

LAYOUT: Final[str] = "committee-info"

LOCK: Final = LoopLock()
"""Held around every read-modify-write of the roster - the feed consumer's, the API's, an import's -
so two writers never each save a whole-roster reading the other has already moved on from."""


@dataclasses.dataclass
class Roster:
    bodies: dict[str, Body]
    layout: Layout | None
    """None until the roster has been seeded from the files: nothing to render them back with."""
    uncarried: dict[str, list[str]] = dataclasses.field(default_factory=dict)
    """By file name, the lines the files at head say that the record, reading them back, cannot carry -
    an edit made round the roster that a commit of the record would take out. Set by `files.for_update`
    alone, and while there are any, the roster commits nothing (`files.UncarriedError`)."""

    @property
    def seeded(self) -> bool:
        return self.layout is not None


@dataclasses.dataclass(frozen=True)
class Change:
    """One change to one body, as the event log records it."""

    body_id: str
    summary: str


@dataclasses.dataclass(frozen=True)
class Provenance:
    """Where a set of changes came from, as the event log records it."""

    source: str
    """`seed`, `feed`, `api` or `import`."""
    by: str | None = None
    publication: str | None = None
    vote: str | None = None
    """A link to the PMC's vote, for a committer added through the API."""


async def load() -> Roster:
    bodies = {row.id: Body.model_validate(row.document) for row in await service.get_roster_bodies()}
    stored = await service.get_roster_layout(LAYOUT)
    layout = Layout.model_validate(stored.layout) if stored is not None else None
    return Roster(bodies=bodies, layout=layout)


def _row(body: Body) -> RosterBody:
    return RosterBody(id=body.id, kind=str(body.kind), current=body.current, document=body.document())


async def save(
    roster: Roster,
    changes: Iterable[Change],
    provenance: Provenance,
    *,
    removed: Iterable[str] = (),
    with_layout: bool = False,
) -> None:
    """Save the bodies these changes touched, log each change, and log what changed in them for the
    roster's consumers (`change_feed`) - except on the first reading of the files, with nothing stored
    yet, which is where the roster starts rather than something that changed in it. Raises `ReadOnlyError` while
    the roster is read-only, and saves nothing: the backstop under every writer of the record, but for
    `save_committed`."""
    await read_only.refuse_to_write()
    await _saved(roster, changes, provenance, removed=removed, with_layout=with_layout)


async def save_committed(
    roster: Roster, changes: Iterable[Change], provenance: Provenance, *, removed: Iterable[str] = ()
) -> None:
    """`save`, for the save that follows a commit of committee-info that landed (`files.save`): not refused, since
    the read-only switch was asked before the commit, and a save refused now would leave svn saying a change the
    record does not."""
    await _saved(roster, changes, provenance, removed=removed)


async def _saved(
    roster: Roster,
    changes: Iterable[Change],
    provenance: Provenance,
    *,
    removed: Iterable[str] = (),
    with_layout: bool = False,
) -> None:
    changes = list(changes)
    removed = list(removed)
    touched = {change.body_id for change in changes if change.body_id in roster.bodies}
    events = [
        RosterEvent(
            body_id=c.body_id,
            source=provenance.source,
            by=provenance.by,
            publication=provenance.publication,
            vote=provenance.vote,
            summary=c.summary,
        )
        for c in changes
    ]
    layout = (
        RosterLayout(name=LAYOUT, layout=roster.layout.model_dump(mode="json"))
        if with_layout and roster.layout is not None
        else None
    )
    previous = (await load()).bodies
    # nothing for an import of reporter's history either: what it fills in is the record catching up
    # on the past, not a change to carry into LDAP
    logged = previous and provenance.source != "import"
    feed = change_feed.changes(previous, roster.bodies, touched, set(removed)) if logged else []
    for row in feed:
        row.source, row.by, row.publication, row.vote = (
            provenance.source,
            provenance.by,
            provenance.publication,
            provenance.vote,
        )
    await service.save_roster(
        [_row(roster.bodies[body_id]) for body_id in sorted(touched)],
        events,
        removed=removed,
        layout=layout,
        changes=feed,
    )
    if feed:
        await change_feed.announce()


def _more_precise(kept: str | None, read: str | None) -> str | None:
    """The record's day where the files say only its month, as `est. 06/2025` does, or say none: none written, or
    none the reader reads, as a yaml `:established: 07/2026`. A day the files say otherwise is theirs."""
    if kept is not None and (read is None or (len(kept) > len(read) and kept.startswith(read))):
        return kept
    return read


def _carry_over(kept: Roster, bodies: dict[str, Body]) -> None:
    """What only the record holds, laid over a fresh reading of the files.

    An ended body is the record's whole: the files stop listing it, or keep only a remnant of it in
    the yaml that reads as some other kind of body, current and with nobody on it. A body ended and
    then listed again by hand stays ended - a body comes back through the board's feed, as a new
    establishment.

    A body renamed by hand takes every line that named it along to its new id. An ended body is laid
    over as a copy, so that `seed` sees such a line move as the body changed."""
    renamed: dict[str, str] = {}
    for body_id, old in kept.bodies.items():
        new = bodies.get(body_id) or _renamed_from(body_id, bodies)
        if not old.current:
            bodies[body_id] = old.model_copy(deep=True)
        elif new is not None:
            _carry_over_body(old, new)
            if new.id != body_id:
                renamed[body_id] = new.id
    for previous, project in renamed.items():
        follow_rename(bodies, previous=previous, project=project)


def _renamed_from(body_id: str, bodies: dict[str, Body]) -> Body | None:
    """The body the files now list under another id, having renamed it by hand - which carries what the
    record held under the old one, committers first: dropped, they would read as having left."""
    return next((body for body in bodies.values() if body.former and body.former[-1].id == body_id), None)


def _carry_over_body(old: Body, new: Body) -> None:
    """Committers, which the files never carry; memberships that ended on a day, which the files forget
    the moment they end; the day a membership began, where the files have no date for it, as the
    directors table has none; the day a body was established, where the files say the month or nothing; every
    rename, with its day, where the files name one previous name and no day; and an office's line, which
    the files never carry - unless the files list it as a committee now, which has none."""
    if new.committers is None:
        new.committers = old.committers
    if new.kind.is_office:
        new.reports_to, new.reports_to_since = old.reports_to, old.reports_to_since
    for membership in new.pmc:
        if membership.joined is None:
            membership.joined = next((m.joined for m in old.pmc if m.uid == membership.uid and m.current), None)
    new.pmc += [m for m in old.pmc if not m.current and not _restated(m, new.pmc)]
    new.established = _more_precise(old.established, new.established)
    new.former = old.former + [f for f in new.former if all(f.id != o.id for o in old.former)]


def _restated(ended: Membership, read: list[Membership]) -> bool:
    """Whether the files list this membership as current, by the day it began - the record's leaving
    then taken back by the files. One with no day is a term of its own: a director who left and was
    seated again is listed undated, and is not the term that ended."""
    return ended.joined is not None and any(m.uid == ended.uid and m.joined == ended.joined for m in read)


def _unchanged(kept: Body | None, read: Body) -> bool:
    """The same body, whichever schema version each was written at."""
    return kept is not None and kept.model_copy(update={"schema_": read.schema_}) == read


def _no_board_lost(kept: Roster, bodies: dict[str, Body]) -> None:
    """A board the record has and the files no longer list is a heading mistyped or a table cut by
    hand, not the board ended: read as written, its whole history would go with it."""
    board = kept.bodies.get(BOARD)
    if board is not None and board.current and BOARD not in bodies:
        raise committee_info.ReadingError("committee-info.txt has no directors table, and the roster has a board")


async def seed(
    ci_text: CommitteeInfo, ci_yaml: CommitteeInfoYaml, yaml_text: str | None, kept: Roster | None = None
) -> Roster:
    """The roster as the files have it, replacing whatever the store held - except what only the
    record holds, where `kept` is the roster it replaces."""
    bodies, layout = committee_info.read(ci_text, ci_yaml, yaml_text)
    found: list[readback.Finding] = []
    lines: list[Change] = []
    if kept is not None:
        _no_board_lost(kept, bodies)
        # what only the board decides, changed round the roster: read before what only the record holds
        # is carried over, which would put a body back that the files listed again after it ended
        found = readback.findings(kept.bodies, bodies)
        _carry_over(kept, bodies)
        lines = [
            Change(office, f"its line to {target} taken off: the files list no office {target}")
            for office, target in drop_unheld_lines(bodies)
        ]
    stale = [row.id for row in await service.get_roster_bodies() if row.id not in bodies]
    roster = Roster(bodies=bodies, layout=layout)
    read = [
        Change(body_id, "read from committee-info.txt and committee-info.yaml")
        for body_id, body in bodies.items()
        if kept is None or not _unchanged(kept.bodies.get(body_id), body)
    ]
    await save(
        roster,
        read + lines,
        Provenance("seed"),
        removed=stale,
        with_layout=True,
    )
    # once the read is saved: one that is not leaves nothing found, to be found again at the next
    await readback.check(found)
    return roster


async def is_seeded() -> bool:
    """Whether the roster has ever been read from the files - one row, rather than the whole roster."""
    return await service.get_roster_layout(LAYOUT) is not None


async def log_changes(rows: list[RosterChange]) -> None:
    """Changes the roster says without a body to hold them - a seat on a board the record does not
    have - logged and announced like any other. Not while the roster is read-only, as `save`."""
    await read_only.refuse_to_write()
    if rows:
        await service.save_roster([], [], changes=rows)
        await change_feed.announce()
