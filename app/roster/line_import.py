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

"""The reporting line of each office that has none, filled once from the board's adopted decisions - the
admin's `POST /admin/roster/import-reporting-lines` (`app.roster.admin`). See "Whom an office reports to" in
docs/roster-service.md.

The feed sets a line from the meeting that decides it on (`reporting_lines`), but the roster skipped every
publication that existed when it was seeded, so an office older than that has none. This reads every decision
recorded, authored or derived (`board_record_client.decisions_since`), and sets each blank office's line from
the newest adopted one filed under it, by the record's own rules (`changes.set_line`). It fills in and never
overwrites: an office with a line keeps it, and a second run changes nothing.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime
import enum
from typing import TYPE_CHECKING, Final

from app.actions import board_record_client
from app.roster import changes, feed, files, store
from app.roster.store import Change

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.roster.record import Body

EVERY_MEETING: Final = datetime.date.min
"""The day `decisions_since` is asked from: every decision the store holds."""

ADOPTED: Final = "approved"
"""The outcome a decision's line, and a creation or an end of an office, is taken from."""

AUTHORED: Final = "authored"

CREATES_OR_ENDS: Final[frozenset[str]] = frozenset({"EstablishOffice", "TerminateOffice"})
"""The kinds of change (`BoardDecision.changes`) that create an office or end one."""


class Outcome(enum.StrEnum):
    SET = "set"
    HAS_A_LINE = "has a line"
    NO_DECISION = "no decision"
    NOT_KEPT = "not kept"
    ENDED = "ended"
    NO_OFFICE = "no office"


@dataclasses.dataclass(frozen=True)
class Row:
    """One office, or one id a decision names that the record holds no office for, and what the import does
    with it: the decision whose line it found, where there is one, and why it sets none, where it does not."""

    office: str
    name: str | None
    outcome: Outcome
    detail: str
    decision: board_record_client.Decision | None = None


@dataclasses.dataclass(frozen=True)
class Imported:
    rows: list[Row]
    changes: list[Change]
    """What the record now says that it did not, as the event log records it."""

    @property
    def lines_set(self) -> int:
        return sum(1 for row in self.rows if row.outcome is Outcome.SET)


def adopted(decisions: Sequence[board_record_client.Decision]) -> list[board_record_client.Decision]:
    """The adopted decisions, oldest meeting first and within one meeting in the order they were taken - and of
    a meeting's decisions on one body, only the authored ones where it has any: what BAT held when the Secretary
    applied the meeting is the record, and the minutes read back a month later only fill in what it lacks
    (`board_records.lines_read_back`). `decisions` newest first, as `decisions_since` answers them."""
    authored = {(d.agenda_id, d.entity_id) for d in decisions if d.origin == AUTHORED}
    kept = [
        decision
        for decision in reversed(decisions)
        if decision.outcome == ADOPTED
        and (decision.origin == AUTHORED or (decision.agenda_id, decision.entity_id) not in authored)
    ]
    # stable: within a meeting the order `decisions_since` gave, oldest first once reversed
    kept.sort(key=lambda decision: decision.agenda_id)
    return kept


def newest_lines(decisions: Sequence[board_record_client.Decision]) -> dict[str, board_record_client.Decision]:
    """By the office it is filed under, the newest of `adopted` decisions that sets a line."""
    return {d.entity_id: d for d in decisions if d.entity_id is not None and d.reports_to is not None}


def created_or_ended(decisions: Sequence[board_record_client.Decision]) -> dict[str, str]:
    """By office, the meeting of the newest of `adopted` decisions that created or ended it: the office each
    such change's action names, or else the body the decision is filed under. A line from before it was the
    line of the office's predecessor, or of an office the board has ended since."""
    meetings: dict[str, str] = {}
    for decision in decisions:
        for entry in decision.changes or ():
            if entry.get("change_type") not in CREATES_OR_ENDS:
                continue
            office = (entry.get("payload") or {}).get("project") or decision.entity_id
            if office is not None:
                meetings[office] = decision.agenda_id
    return meetings


def _left(body: Body, found: board_record_client.Decision | None, began: str | None) -> Row | None:
    """The row of an office the import leaves as it is, or None where it is one to fill. `began` is the meeting
    that last created or ended it."""
    if not body.current:
        return Row(body.id, body.name, Outcome.ENDED, f"ended on {body.retired}: not filled", found)
    if body.reports_to is not None:
        detail = f"has its line already, to {body.reports_to} since {body.reports_to_since}: left as it is"
        return Row(body.id, body.name, Outcome.HAS_A_LINE, detail, found)
    if found is None:
        return Row(body.id, body.name, Outcome.NO_DECISION, "no adopted decision of the board sets its line")
    if began is not None and found.agenda_id < began:
        detail = (
            f"not kept: the line to {found.reports_to} set on {found.agenda_id} is older than the decision of"
            f" {began} that created or ended {body.id}"
        )
        return Row(body.id, body.name, Outcome.NOT_KEPT, detail, found)
    return None


def fill(bodies: dict[str, Body], decisions: Sequence[board_record_client.Decision]) -> Imported:
    """Every current office with no line given the one the newest adopted decision filed under it sets, where
    the record keeps it (`changes.set_line`). Changes `bodies`; what it did, and why it did nothing, office by
    office.

    Only the newest line: where the record cannot keep it, the office stays blank rather than taking an older
    one, which a later decision replaced. Nor one older than the decision that last created or ended the office
    (`created_or_ended`), which the record cannot always tell for itself: an office with no `office_since` nor
    `established`. The lines are set in the order of their meetings, so of two that would close a loop the
    newer one is not kept, as it would not be had the feed set them."""
    taken = adopted(decisions)
    newest, began = newest_lines(taken), created_or_ended(taken)
    offices = sorted((body for body in bodies.values() if body.kind.is_office), key=lambda body: body.id)
    rows: dict[str, Row] = {}
    to_fill: list[board_record_client.Decision] = []
    for body in offices:
        found = newest.get(body.id)
        left = _left(body, found, began.get(body.id))
        if left is not None:
            rows[body.id] = left
        elif found is not None:
            to_fill.append(found)
    made: list[Change] = []
    for decision in sorted(to_fill, key=lambda decision: decision.agenda_id):
        office, line, on = decision.entity_id or "", decision.reports_to or "", decision.agenda_id
        name = bodies[office].name
        try:
            changes.set_line(bodies, office=office, reports_to=line, on=on)
        except changes.LineNotKeptError as ex:
            rows[office] = Row(office, name, Outcome.NOT_KEPT, f"not kept: {ex}", decision)
            continue
        made.append(Change(office, f"reports to {line}, from the meeting of {on}: {decision.title}"))
        rows[office] = Row(office, name, Outcome.SET, f"set: reports to {line} from {on}", decision)
    unheld = [
        Row(entity, None, Outcome.NO_OFFICE, f"the roster holds no office {entity}", decision)
        for entity, decision in sorted(newest.items())
        if entity not in rows
    ]
    return Imported(rows=[rows[body.id] for body in offices] + unheld, changes=made)


class FeedUnavailableError(RuntimeError):
    """The board records feed cannot be asked for the decisions, so nothing was read or imported: raised only
    where the feed is asked (`_decisions`), so that nothing else that does not answer is said to be the feed.
    A refusal is not one: asking again would not help."""


async def _decisions() -> list[board_record_client.Decision]:
    try:
        return await board_record_client.decisions_since(EVERY_MEETING)
    except board_record_client.UnavailableError as ex:
        raise FeedUnavailableError(str(ex)) from ex


async def preview() -> tuple[Imported, bool]:
    """What the import would do now, laid over a copy of the record and saved nowhere - and whether the roster
    has been seeded, without which it holds no office yet. Reads only: the import seeds it."""
    roster = await store.load()
    return fill(copy.deepcopy(roster.bodies), await _decisions()), roster.seeded


async def run(by: str | None) -> Imported:
    """The import, saved: each line set logged as an event of source `import`, by `by`. Under the roster's lock,
    seeding it first, and over the files at head, as every writer is (`files.for_update`). Saves nothing where
    it sets nothing. Raises `files.UncarriedError` where the files say something the record cannot carry."""
    decisions = await _decisions()

    async def laid_over() -> Imported:
        async with files.for_update() as roster:
            imported = fill(roster.bodies, decisions)
            if imported.changes:
                await files.save(roster, imported.changes, store.Provenance("import", by=by))
            return imported

    async with store.LOCK:
        await feed.ensure_seeded()
        return await files.again_if_out_of_date(laid_over)
