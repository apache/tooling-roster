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

"""Hand edits, checked as the roster reads them back.

committee-info.txt and .yaml are still changed round the roster - by hand, and by Whimsy - and the
roster reads such an edit back in (`store.seed` with the record it held). A body established, ended,
renamed or listed again after it ended, a PMC's or a board committee's chair changed, or an office
holder changed, is the board's to decide, so for each the roster looks for the board's decision: an
approved one in the last year about that body, or naming it in any of its changes - a merge is filed
under the PMC it creates - that carries a change of that kind, and, for a chair or a holder, names
that person where it names anybody. The finding is kept either way, with the decision or without one,
for the Secretary to read on the Directory page.

What the board does not decide is not checked. A PMC adds its own members, without a resolution -
Whimsy sends board@ a NOTICE of each - and the directors change after the members' meeting by hand.
The President sets up and ends a President's committee and appoints its chair, and anybody may resign,
which leaves a chair or an office vacant.

A decision is not always recorded when the edit is read: a resolution the apply parked for the
Secretary to carry out by hand has no authored record, and the derived one arrives when the minutes
are published, a month on. So a finding without a decision says that none was found, and no more.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
from typing import TYPE_CHECKING, Any, Final

from app.actions import board_record_client
from app.roster import service as roster_service
from app.roster.record import VACANT, Kind
from app.roster.tables import RosterReadback

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.roster.record import Body

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

WITHIN: Final[datetime.timedelta] = datetime.timedelta(days=365)
"""How far back a decision is looked for: a file trails the board, but not by a year."""

_CARRIED_BY: Final[dict[str, frozenset[str]]] = {
    "established": frozenset({"EstablishCommittee", "EstablishOffice", "ChangeBoardCommittee"}),
    "ended": frozenset({"TerminateCommittee", "TerminateOffice", "ChangeBoardCommittee"}),
    "renamed": frozenset({"RenameCommittee"}),
    "chair": frozenset({"ChangeCommitteeChair", "EstablishCommittee"}),
    "holder": frozenset({"ChangeOfficer", "EstablishOffice"}),
}
"""Each kind of change, and the changes a decision records that carry it."""

_WHO: Final[dict[str, str]] = {"chair": "chair", "holder": "holder"}
"""For a change of who holds a body, the key a decision's action names that person under."""


@dataclasses.dataclass(frozen=True)
class Finding:
    body_id: str
    body_name: str
    change: str
    summary: str
    ids: tuple[str, ...]
    """Every id the body has had, which a decision may name it by."""
    was: str | None = None
    now: str | None = None
    """Who held the chair or the office before and after, for a change of who holds it."""


def _ids(body: Body) -> tuple[str, ...]:
    return (body.id, *(former.id for former in body.former))


def _who_changed(before: Body, body: Body) -> tuple[str, str | None, str | None] | None:
    """`(change, was, now)` where who holds the body changed in a way only the board decides: not a
    resignation, which leaves it vacant, and not a President's committee's chair, the President's."""
    if body.kind.is_office:
        change, was, now = "holder", before.holder, body.holder
    elif body.kind in (Kind.PMC, Kind.BOARD_COMMITTEE):
        change, was, now = "chair", before.chair, body.chair
    else:
        return None
    return (change, was, now) if was != now and now not in (None, VACANT) else None


_NOT_THE_BOARDS: Final[frozenset[Kind]] = frozenset({Kind.BOARD, Kind.PRESIDENTS_COMMITTEE})
"""What the board does not establish or end: its own directors, the members' to elect, and the President's
committees, the President's to set up."""


def _changed(before: Body | None, body: Body, *, same_id: bool = True) -> list[Finding]:
    """What changed on one body the files list, against the record of it - None for one it lacked.
    `same_id` is false for a body renamed by hand to a new id, whose rename is said already."""

    def said(change: str, summary: str, was: str | None = None, now: str | None = None) -> Finding:
        return Finding(body.id, body.name, change, summary, _ids(body), was, now)

    if before is None:
        return [said("established", f"{body.name} listed")] if body.current else []
    if not before.current:
        return [said("established", f"{body.name} listed again after it ended")] if body.current else []
    if not body.current:
        return [said("ended", f"{body.name} ended")]
    if before.kind != body.kind:
        # a body moved to another table of section 1 - a PMC that became an office - ended as what it was
        moved = [(before.kind, said("ended", f"{before.name} no longer listed as a {before.kind}"))]
        moved += [(body.kind, said("established", f"{body.name} listed as a {body.kind}"))]
        return [finding for kind, finding in moved if kind not in _NOT_THE_BOARDS]
    found = []
    if same_id and before.name != body.name:
        found.append(said("renamed", f"renamed from {before.name} to {body.name}"))
    who = _who_changed(before, body)
    if who is not None:
        change, was, now = who
        found.append(said(change, f"{change} {was or 'none'} to {now}", was, now))
    return found


def _renamed(kept: Mapping[str, Body], body: Body) -> Body | None:
    """The record's body this one is, renamed by hand: it lists the record's id as its previous one."""
    return kept.get(body.former[-1].id) if body.id not in kept and body.former else None


def findings(kept: Mapping[str, Body], read: Mapping[str, Body]) -> list[Finding]:
    """What the board alone decides that changed between the record as it was and the files as read -
    read as the files have it, before what only the record holds is carried over, so that a body ended
    in the record and listed again by hand is seen. The board itself is the members' and the files'."""
    found: list[Finding] = []
    renamed_away = set()
    for body in read.values():
        before = kept.get(body.id)
        was = _renamed(kept, body)
        if was is not None:
            before = was
            renamed_away.add(was.id)
        if body.kind in _NOT_THE_BOARDS and (before is None or before.kind in _NOT_THE_BOARDS):
            continue
        if was is not None:
            found.append(Finding(body.id, body.name, "renamed", f"renamed from {was.name} to {body.name}", _ids(body)))
        found += _changed(before, body, same_id=was is None)
    found += [
        Finding(body.id, body.name, "ended", f"{body.name} no longer listed", _ids(body))
        for body in kept.values()
        if body.current and body.kind not in _NOT_THE_BOARDS and body.id not in read and body.id not in renamed_away
    ]
    return found


def _entries(decision: board_record_client.Decision, finding: Finding) -> list[dict[str, Any]]:
    """The decision's changes of the finding's kind about the finding's body: those whose action names it,
    and, where the decision is filed under the body, its first change where that names no body - the part a
    decision is filed by. A merge is filed under the PMC it creates, and the PMCs it ends are its other
    changes, which are not this body's whether or not their actions say whose they are: a decision whose
    actions are withheld, or one never carried, names nobody in any of them."""
    filed_under = decision.entity_id in finding.ids
    return [
        e
        for index, e in enumerate(decision.changes or ())
        if e.get("change_type") in _CARRIED_BY[finding.change]
        and (
            (project := (e.get("payload") or {}).get("project")) in finding.ids
            or (project is None and filed_under and index == 0)
        )
    ]


Appointed = dict[tuple[str, str], frozenset[str]]
"""Who each meeting appointed to each office, by `(agenda_id, office_id)`."""


def _appointed(appointments: list[board_record_client.Appointment]) -> Appointed:
    found: dict[tuple[str, str], set[str]] = {}
    for appointment in appointments:
        # a resignation names who left, not who holds it
        if appointment.person_uid is not None and appointment.verb in ("appointed", "reappointed"):
            found.setdefault((appointment.agenda_id, appointment.office_id), set()).add(appointment.person_uid)
    return {key: frozenset(uids) for key, uids in found.items()}


def _named(
    decision: board_record_client.Decision, entries: list[dict[str, Any]], finding: Finding, appointed: Appointed
) -> list[str | None]:
    """Who the decision's entries put into the body. A `ChangeOfficer` has no action, so no payload to
    name anybody in: the meeting's appointments to the office say who it was."""
    key = _WHO[finding.change]
    named: list[str | None] = []
    for entry in entries:
        who = (entry.get("payload") or {}).get(key)
        if who is None and finding.change == "holder":
            people = [uid for office in finding.ids for uid in appointed.get((decision.agenda_id, office), ())]
            named += people or [None]
        else:
            named.append(who)
    return named


def _matching(
    finding: Finding, decisions: list[board_record_client.Decision], appointed: Appointed
) -> tuple[board_record_client.Decision, bool] | None:
    """The newest approved decision that carries the finding, and whether it names who now holds the
    body - None where none carries it, or every one that names somebody names somebody else."""
    for decision in decisions:
        if decision.outcome not in (None, "approved"):
            continue
        entries = _entries(decision, finding)
        if not entries:
            continue
        if finding.change not in _WHO:
            return decision, True
        named = _named(decision, entries, finding, appointed)
        if finding.now in named:
            return decision, True
        if all(who is None for who in named):
            return decision, False
    return None


def _row(
    finding: Finding, match: tuple[board_record_client.Decision, bool] | None, *, checked: bool = True
) -> RosterReadback:
    decision, says_who = match if match is not None else (None, False)
    return RosterReadback(
        body_id=finding.body_id,
        body_name=finding.body_name,
        change=finding.change,
        summary=finding.summary,
        was=finding.was,
        now=finding.now,
        decision_id=decision.id if decision is not None else None,
        decision_title=decision.title if decision is not None else None,
        decision_agenda=decision.agenda_id if decision is not None else None,
        decision_says_who=says_who,
        checked=checked,
    )


async def check(found: list[Finding], today: datetime.date | None = None) -> list[RosterReadback]:
    """Look for the board's decision behind each finding, and keep each with it or without it. Called
    once the read it came from is saved, so a read that is not saved leaves nothing to be found twice.
    Never raises: the check is a record of the read, not a condition of it. Where the decisions cannot
    be read, each finding is kept unchecked rather than dropped, since the record already holds the edit
    and it is not read back again; only where nothing can be kept does the log alone say which."""
    if not found:
        return []
    since = (today or datetime.datetime.now(datetime.UTC).date()) - WITHIN
    try:
        decisions = await board_record_client.decisions_since(since)
        appointed = _appointed(await board_record_client.appointments_since(since))
        rows = [_row(finding, _matching(finding, decisions, appointed)) for finding in found]
    except Exception:
        _LOGGER.exception("roster: could not read the board's decisions to check what was read back")
        rows = [_row(finding, None, checked=False) for finding in found]
    try:
        await roster_service.save_roster_readbacks(rows)
    except Exception:
        _LOGGER.exception(
            "roster: could not keep what was read back from committee-info, and will not again: %s",
            "; ".join(f"{f.body_id}: {f.summary}" for f in found),
        )
        return []
    for row in rows:
        if row.decision_id is None:
            _LOGGER.warning("roster: committee-info %s: %s, and no board decision found", row.body_id, row.summary)
    return rows
