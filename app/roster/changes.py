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

"""Every change the roster can undergo, on the record and nothing else.

The feed consumer and the write API both change the roster through these, so a body established by
the board and one corrected by hand are the same kind of edit. Each is idempotent - applied to a
record that already says it, it changes nothing - because the files the roster is seeded from have
usually been written by BAT's own apply before the feed that describes the same decision is read.

What each writes agrees with what `app.models.committee_changes` writes into the files, for as long
as both exist: the same site for a new project, the same date on a new member.
`tests/roster/test_roster_committee_info.py` holds them to it, rendering each one beside what the apply writes
for the same resolution.
"""

from __future__ import annotations

import dataclasses

from app.roster.record import BEFORE_TRACKING, BOARD, VACANT, Body, Former, Kind, Membership


class RefusedChangeError(ValueError):
    """The change contradicts the record - a rename onto another body's id, say."""


class LineNotKeptError(ValueError):
    """A reporting line the record cannot keep: for an office it does not hold, or to a body it does not.
    Not a refusal: what else the decision did stands (`feed.apply_document`)."""


class ClosesALoopError(LineNotKeptError):
    """A line not kept because it would close a loop - which, against the rest of its meeting's lines, it
    may not (`reporting_lines.set_by`)."""


def _join(memberships: list[Membership], uid: str, joined: str | None) -> bool:
    if any(m.uid == uid and m.current for m in memberships):
        return False
    memberships.append(Membership(uid=uid, joined=joined))
    return True


def _leave(memberships: list[Membership], uid: str, left: str) -> bool:
    """Dated, always: a departure is the one date no snapshot can recover afterwards."""
    for membership in memberships:
        if membership.uid == uid and membership.current:
            joined = membership.joined
            if joined is not None and joined != BEFORE_TRACKING and left < joined:
                raise RefusedChangeError(f"{uid} cannot have left on {left}, before joining on {joined}")
            membership.left = left
            return True
    return False


@dataclasses.dataclass(frozen=True)
class Establishment:
    """A PMC the board established, as the feed's `establish` action and the decision's scope say it."""

    project: str
    name: str
    chair: str
    members: list[str]
    scope: str | None = None


def establish(bodies: dict[str, Body], establishment: Establishment, on: str) -> bool:
    """A PMC the board established. False where the record already has it, current."""
    existing = bodies.get(establishment.project)
    if existing is not None and existing.current:
        return False
    body = Body(
        id=establishment.project,
        kind=Kind.PMC,
        name=establishment.name,
        chair=establishment.chair,
        established=on,
        # as `EstablishCommittee` writes it: an empty description where the resolution conferred no scope
        description=establishment.scope or "",
        site=f"https://{establishment.name.lower()}.apache.org",
    )
    for uid in establishment.members:
        _join(body.pmc, uid, on)
    bodies[establishment.project] = body
    return True


def terminate(
    bodies: dict[str, Body], *, project: str, on: str, merged_into: str | None = None, joining: list[str] | None = None
) -> bool:
    """A PMC the board ended, and where its works went - the Attic, or another PMC and some of its people.

    Not an office under its id, which is the PMC once an office took it over (`take_over`): the record of
    that meeting laid over the roster again finds the office there and leaves it."""
    changed = False
    body = bodies.get(project)
    if body is not None and body.current and not body.kind.is_office:
        body.retired = on
        if merged_into is not None and merged_into in bodies:
            body.merged_into = merged_into
        changed = True
    destination = bodies.get(merged_into) if merged_into else None
    if destination is not None:
        for uid in joining or []:
            changed |= _join(destination.pmc, uid, on)
    return changed


def rename(bodies: dict[str, Body], *, previous: str, project: str, name: str, on: str) -> bool:
    """A PMC the board renamed. The body moves to its new id and remembers the old one."""
    body = bodies.get(previous)
    if body is None:
        # already moved, which is what a record seeded after the apply wrote the file looks like
        return False
    if project != previous and project in bodies:
        raise RefusedChangeError(f"{project} is already another body's id; {previous} cannot be renamed onto it")
    del bodies[previous]
    body.former.append(Former(id=previous, name=body.name, until=on))
    body.id = project
    body.name = name
    body.site = f"https://{project}.apache.org/"
    bodies[project] = body
    # no line follows it: a line ends only at an office or the board, and the board renames a PMC. An office
    # renamed by hand in the files takes its lines along (`follow_rename`, from `store._carry_over`)
    return True


def follow_rename(bodies: dict[str, Body], *, previous: str, project: str) -> None:
    """Every office whose line named a body by the id it was renamed from, now naming it by its new one."""
    for body in bodies.values():
        if body.reports_to == previous:
            body.reports_to = project


def drop_line(body: Body) -> None:
    """The line taken off an office: the day it was set first, which the model holds only beside a line."""
    body.reports_to_since = None
    body.reports_to = None


def _closes_a_loop(bodies: dict[str, Body], office: str, reports_to: str) -> bool:
    """Whether following the lines up from `reports_to` comes back to `office`: to the board, a body with no
    line, or an ended one, it does not."""
    seen: set[str] = set()
    at: str | None = reports_to
    while at is not None and at != BOARD and at not in seen:
        if at == office:
            return True
        seen.add(at)
        body = bodies.get(at)
        at = body.reports_to if body is not None and body.current else None
    return False


def _why_not_held(bodies: dict[str, Body], office: str) -> str | None:
    """Why `office` is no current office of the record, or None where it is one."""
    body = bodies.get(office)
    if body is None or not body.kind.is_office:
        return f"the roster has no office {office}"
    return None if body.current else f"{office} has ended"


def _why_not_kept(bodies: dict[str, Body], office: str, reports_to: str, on: str) -> str | None:
    """Why the record would not keep this line, or None - a loop aside (`_closes_a_loop`). A line ends at the
    board or at a current office the record holds, and is no older than the line it would replace, nor than
    the office it is set for."""
    if (why := _why_not_held(bodies, office)) is not None:
        return why
    if reports_to == office:
        return f"{office} cannot report to itself"
    if reports_to != BOARD and (why := _why_not_held(bodies, reports_to)) is not None:
        return why
    body = bodies[office]
    if body.reports_to_since is not None and on < body.reports_to_since:
        return f"the line to {body.reports_to} set on {body.reports_to_since} is newer"
    # an office ended and created again under its id: its predecessor's lines are not its own
    began = body.office_since or body.established
    if began is not None and on < began:
        return f"{office} was created on {began}, after it"
    return None


def set_line(bodies: dict[str, Body], *, office: str, reports_to: str, on: str) -> bool:
    """The body an office's holder reports to, as a decision of the board taken at the meeting of `on` set it.
    False where the record already says it, from that meeting.

    Not kept (`LineNotKeptError`) where the record holds no such office, or it has ended; where the line ends
    at no current office the record holds, nor the board, or at the office itself; where a later meeting set
    the office's line - a meeting published again after a later one carries its decisions again, and the
    newest adopted decision is the line the record keeps - or the office was created after it; and
    (`ClosesALoopError`) where it closes a loop. A later decision of the same meeting has the last word."""
    body = bodies.get(office)
    if body is not None and (body.reports_to, body.reports_to_since) == (reports_to, on):
        return False
    if (why := _why_not_kept(bodies, office, reports_to, on)) is not None:
        raise LineNotKeptError(f"the line of {office} to {reports_to} set on {on}: {why}")
    if _closes_a_loop(bodies, office, reports_to):
        raise ClosesALoopError(
            f"the line of {office} to {reports_to} set on {on}: {reports_to} reports to {office}, by its own line"
            " or through others"
        )
    body = bodies[office]
    body.reports_to = reports_to
    body.reports_to_since = on
    return True


def drop_unheld_lines(bodies: dict[str, Body]) -> list[tuple[str, str]]:
    """Every line that ends at an id the record no longer holds as an office, nor the board, taken off - a
    target the files stopped listing, or list now as a committee: `(office, the id its line named)`."""
    dropped: list[tuple[str, str]] = []
    for body in bodies.values():
        target = body.reports_to
        if target is None or target == BOARD:
            continue
        held = bodies.get(target)
        if held is None or not held.kind.is_office:
            drop_line(body)
            dropped.append((body.id, target))
    return dropped


def change_chair(bodies: dict[str, Body], *, project: str, chair: str) -> bool:
    body = bodies.get(project)
    if body is None or body.chair == chair:
        return False
    body.chair = chair
    return True


def change_holder(bodies: dict[str, Body], *, office: str, holder: str) -> bool:
    """The holder of an office the record already has. The feed has no verb that creates one."""
    body = bodies.get(office)
    if body is None or not body.kind.is_office or body.holder == holder:
        return False
    body.holder = holder
    return True


def add_pmc_member(body: Body, uid: str, joined: str | None) -> bool:
    return _join(body.pmc, uid, joined)


def remove_pmc_member(body: Body, uid: str, left: str) -> bool:
    return _leave(body.pmc, uid, left)


def add_committer(body: Body, uid: str, joined: str | None) -> bool:
    if body.committers is None:
        body.committers = []
    return _join(body.committers, uid, joined)


def remove_committer(body: Body, uid: str, left: str) -> bool:
    return _leave(body.committers or [], uid, left)


def establish_office(bodies: dict[str, Body], *, office: str, name: str, holder: str, on: str) -> bool:
    """An office the board created, as an additional office - where `EstablishOffice` puts it in the file."""
    existing = bodies.get(office)
    if existing is not None and not existing.kind.is_office:
        raise RefusedChangeError(f"{office} is a committee's id; an office cannot be created under it")
    if existing is not None and existing.current:
        return False
    bodies[office] = Body(id=office, kind=Kind.ADDITIONAL_OFFICE, name=name, holder=holder, established=on)
    return True


def take_over(bodies: dict[str, Body], *, office: str, name: str, holder: str, on: str) -> bool:
    """The office created to take over the works of the PMC of its id, which the same decision ended: the
    body becomes the office rather than the id being refused. Where that PMC is not there to become it,
    the office is created as any other is."""
    existing = bodies.get(office)
    if existing is not None and existing.kind.is_office and existing.office_since == on:
        # this decision took it over already: applied again, after a later meeting ended the office, it
        # would found the office afresh and drop the history it carries
        return False
    if existing is None or existing.kind != Kind.PMC or existing.retired != on:
        return establish_office(bodies, office=office, name=name, holder=holder, on=on)
    existing.kind, existing.name, existing.holder, existing.chair = Kind.ADDITIONAL_OFFICE, name, holder, None
    existing.retired, existing.office_since = None, on
    # its PMC ended that day, though its members may go on in the officer's committee
    for uid in existing.members():
        _leave(existing.pmc, uid, on)
    return True


def terminate_office(bodies: dict[str, Body], *, office: str, on: str) -> bool:
    body = bodies.get(office)
    if body is None or not body.current or not body.kind.is_office:
        return False
    body.retired = on
    return True


def resign(body: Body, uid: str, on: str) -> str | None:
    """What `uid` holds on this body, given up: an office or a chair left vacant, a seat on the board
    left on `on`. What they gave up, in a few words, or None where they held nothing here.

    A PMC member leaving the PMC is not this: that is the member taken off it."""
    if uid == VACANT:
        return None
    if body.kind.is_office and body.holder == uid:
        body.holder = VACANT
        return f"{uid} resigned as {body.name}, on {on}"
    if not body.kind.is_office and body.chair == uid:
        body.chair = VACANT
        return f"{uid} resigned as the chair of {body.name}, on {on}"
    if body.kind == Kind.BOARD and _leave(body.pmc, uid, on):
        return f"{uid} resigned from the board, on {on}"
    return None


def appoint_chair(body: Body, uid: str) -> bool:
    """The chair the President appoints, of a President's committee."""
    if body.kind != Kind.PRESIDENTS_COMMITTEE:
        raise RefusedChangeError(f"the chair of {body.name} is the board's to appoint, not the President's")
    if body.chair == uid:
        return False
    body.chair = uid
    return True
