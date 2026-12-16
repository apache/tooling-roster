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

"""Who joined and who left one body in a window of days, from the roster's change log
(`app.roster.change_feed`), and whether that log covers the window. Asked through
`client.membership_changes`.

The log covers the PMC between two times. It starts at the latest of the roster's first reading of the
files (the first `seed` event), its first logged change and its first recorded reading: the log was added
after the roster (apache/tooling-agenda#950), and nothing marked when it began, so its first row is the
earliest moment it is known to have been kept - and the readings are recorded only since the roster's
revision 0006, and without the reading before it a change read in cannot be placed. It runs to the last
reading of the files that succeeded (`RosterReading`). Between those two the readings must also follow
each other within `READING_GAP`: where they lapse - the files unreadable, BAT down - a change is logged
late. A window is covered only where it lies wholly inside, with no lapse in it. One that is not is
answered as not covered, never as a window in which nobody joined or left.

When a change was made decides the window it is in (`_placed`). One the roster made - through the API, or
from the board's feed - was made when it was logged. One read from the files (`seed`) was made round the
roster, at some time after the reading before the one that read it in, and is in a window only where all
of that stretch is. Where the stretch runs across the window's start or end, the change cannot be placed
on either side, and the window is not covered there: `unplaced` says between which readings. A reading in
the first hour of a day (`FIRST_HOUR`) counts as made at its midnight: a rule's send reads the files again
as it starts (`client.refresh`), so what it finds is the day before's - an edit made in those minutes is
placed a day early, where otherwise it would be placed in no window at all. A change the record dates
(`on`) is placed on that day instead.

The log covers no committers. The files never carry them, so a reading of the files never changes
them; an import of reporter's history logs nothing (`store.save`); and the write API logs only the
changes made through it, while a committer added or removed in LDAP round BAT never reaches the record.
What the log holds of them is answered all the same, and is not the whole of what changed.

History filled in from older sources (apache/tooling-migration#37) is in a table of its own
(`RosterHistory`), never in this log, which is consumed: carried into LDAP and announced. It is kept under the
body's id now, and moved along by a rename (`service.save_roster`), so it is read under that id alone. Each
source says from when to when it is whole for a body's role, and which windows in that it could not read
(`RosterHistoryCoverage`). Where the log covers a role, a source is counted up to where the log begins, so
that a source reaching into the log's own stretch says nothing twice. A window is covered where the log and
the sources together cover every moment of it (`_covers`); `covered_from` and `covered_until` are the run of
them, back to back, that ends last - so a backfill that stops short of where the log begins leaves them where
the log alone puts them. A change from
a source is placed on its day where the source gives one, and otherwise between the reading before it and
the one that first shows it: in the window only where both are (`_history_placed`).
"""

from __future__ import annotations

import dataclasses
import datetime
import itertools
from typing import TYPE_CHECKING, Any, Final

from app.roster import feed, service, store
from app.roster.record import BEFORE_TRACKING, Body, Kind, What

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.roster.record import Membership
    from app.roster.tables import RosterChange, RosterHistory, RosterHistoryCoverage

READING_GAP: Final = datetime.timedelta(hours=30)
"""The longest two readings of the files may lie apart for the log to cover the time between: the daily
reading (`tasks.check_roster_against_the_files`), a day apart, and six hours for one that runs late."""

ROLES: Final = service.HISTORY_ROLES
"""Each role, as a body's document names it, and the changes that join and leave it."""

_LEAVING: Final = frozenset({What.LEFT, What.COMMITTER_LEFT})

_OBSERVED: Final = "observed"
"""The source the change log is named as among a role's `coverage`: what the roster saw itself."""


def _midnight(day: datetime.date) -> datetime.datetime:
    return datetime.datetime.combine(day, datetime.time.min, datetime.UTC)


FIRST_HOUR: Final = datetime.timedelta(hours=1)
"""How long after midnight a reading still counts as made at it: a rule's send reads the files again as it
starts (`client.refresh`), in the hour's task at midnight, after the rules before it."""

_FOREVER: Final = datetime.datetime.max.replace(tzinfo=datetime.UTC)
_NEVER: Final = datetime.datetime.min.replace(tzinfo=datetime.UTC)


async def _log_began(readings: Sequence[datetime.datetime]) -> datetime.datetime | None:
    """The latest of the roster's first reading of the files, its first logged change and its first recorded
    reading."""
    seeded = await service.get_first_roster_event("seed")
    first = await service.get_roster_changes(limit=1)
    if seeded is None or not first or not readings:
        return None
    return max(seeded.at, first[0].at, readings[0])


def _counted_at(reading: datetime.datetime) -> datetime.datetime:
    """When a reading counts as made: at its midnight in the first hour of its day (`FIRST_HOUR`)."""
    midnight = _midnight(reading.astimezone(datetime.UTC).date())
    return midnight if reading - midnight < FIRST_HOUR else reading


type _Span = tuple[datetime.datetime, datetime.datetime]


@dataclasses.dataclass(frozen=True)
class _Stretch:
    """From when to when one source covers a role, and the windows inside that it does not: open at both
    ends, so that a window may end, or begin, on the moment one does."""

    source: str
    start: datetime.datetime
    end: datetime.datetime
    gaps: tuple[_Span, ...] = ()

    def pieces(self) -> list[_Span]:
        """What it covers: its stretch with its gaps cut out."""
        found, at = [], self.start
        for begins, ends in sorted(self.gaps):
            if begins > at:
                found.append((at, min(begins, self.end)))
            at = max(at, ends)
        if at <= self.end:
            found.append((at, self.end))
        return found

    def answered(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "covered_from": self.start.isoformat(),
            "covered_until": self.end.isoformat(),
            "gaps": [{"from": begins.isoformat(), "until": ends.isoformat()} for begins, ends in self.gaps],
        }


def _joined(spans: Sequence[_Span]) -> list[_Span]:
    """The spans merged where one reaches the next."""
    merged: list[_Span] = []
    for begins, ends in sorted(spans):
        if merged and begins <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], ends))
        else:
            merged.append((begins, ends))
    return merged


def _observed(began: datetime.datetime | None, readings: Sequence[datetime.datetime]) -> _Stretch | None:
    """The log's stretch of the PMC: from where it began to the last reading, without each lapse between two
    readings more than `READING_GAP` apart - in which a change is logged late."""
    if began is None:
        return None
    lapses = tuple(
        (earlier, later)
        for earlier, later in itertools.pairwise(readings)
        if later - earlier > READING_GAP and later > began
    )
    return _Stretch(_OBSERVED, began, readings[-1], lapses)


def _backfilled(rows: Sequence[RosterHistoryCoverage], until: datetime.datetime) -> list[_Stretch]:
    """Each source's stretch, cut at `until`: where the log begins, what the log covers is the log's."""
    stretches = []
    for row in rows:
        end = min(row.covered_until, until)
        if row.covered_from >= end:
            continue
        gaps = (
            (datetime.datetime.fromisoformat(gap["from"]), datetime.datetime.fromisoformat(gap["until"]))
            for gap in row.gaps
        )
        stretches.append(_Stretch(row.source, row.covered_from, end, tuple(gap for gap in gaps if gap[0] < end)))
    return stretches


def _covers(stretches: Sequence[_Stretch], window: _Span) -> bool:
    """Whether the stretches together cover every moment of the window."""
    start, end = window
    return any(
        begins <= start and end <= ends
        for begins, ends in _joined([piece for stretch in stretches for piece in stretch.pieces()])
    )


def _role(
    stretches: Sequence[_Stretch], window: _Span, placed: tuple[list[dict[str, Any]], list[dict[str, Any]]]
) -> dict[str, Any]:
    """One role's answer. `covered_from` and `covered_until` are the run of stretches, back to back and gaps
    and all, that ends last: where the record of the role starts and runs to."""
    changes, unplaced = placed
    runs = _joined([(stretch.start, stretch.end) for stretch in stretches])
    covered_from, covered_until = runs[-1] if runs else (None, None)
    return {
        "covered_from": covered_from.isoformat() if covered_from is not None else None,
        "covered_until": covered_until.isoformat() if covered_until is not None else None,
        "covered": _covers(stretches, window) and not unplaced,
        "changes": changes,
        "unplaced": unplaced,
        "coverage": [stretch.answered() for stretch in sorted(stretches, key=lambda s: s.start)],
    }


IN, OUT, UNPLACED = "in", "out", "unplaced"


def _placed(
    change: RosterChange,
    on: str | None,
    readings: Sequence[datetime.datetime],
    window: tuple[datetime.datetime, datetime.datetime],
) -> tuple[str, datetime.datetime | None]:
    """Whether a change is in the window, outside it, or cannot be placed on either side of an edge of it; and,
    for one read from the files, the reading after which it was made (None where none was recorded before)."""
    start, end = window
    if on is not None:
        return _on_day(on, window), None
    if change.source != "seed":
        return (IN if start <= change.at < end else OUT), None
    before = [reading for reading in readings if reading < change.at]
    after = _counted_at(before[-1]) if before else None
    return _between_readings(after, _counted_at(change.at), window), after


def _on_day(on: str, window: _Span) -> str:
    """Whether a change made on the day `on` is in the window."""
    start, end = window
    day = _midnight(datetime.date.fromisoformat(on))
    return IN if start <= day < end else OUT


def _between_readings(after: datetime.datetime | None, made_by: datetime.datetime, window: _Span) -> str:
    """Whether a change made after the reading `after` (None where there was none before it), and by the one at
    `made_by`, is in the window, outside it, or cannot be placed on either side of an edge of it."""
    start, end = window
    if made_by <= start or (after is not None and after >= end):
        return OUT
    if after is not None and after >= start and made_by <= end:
        return IN
    return UNPLACED


def _dated(change: RosterChange, memberships: Sequence[Membership]) -> str | None:
    """The day the record says this change happened: the latest day of the uid's joining, or leaving, that is
    not after the roster logged it. None where the record dates none - `before-tracking`, or no day."""
    logged = change.at.date().isoformat()
    days = (m.left if change.change in _LEAVING else m.joined for m in memberships if m.uid == change.uid)
    return max((d for d in days if d is not None and d != BEFORE_TRACKING and d <= logged), default=None)


def _ending(row: RosterChange, body: Body) -> dict[str, Any]:
    """How the PMC ended: merged into another body, made an office under its id, or sent to the Attic."""
    if row.detail:
        how, on = "merged", body.retired
    elif body.kind.is_office:
        how, on = "office", body.office_since
    else:
        how, on = "attic", body.retired
    return {"at": row.at.isoformat(), "how": how, "on": on}


def _ended_as_a_pmc(row: RosterChange) -> bool:
    return row.change == What.ENDED and not Kind(row.body_kind).is_office


def _the_end(row: RosterChange) -> bool:
    """A LEFT row logged under an office's kind: the save that made a PMC the office of its id logs the PMC's
    ENDED under the kind it had, and every member's LEFT under the office's (`change_feed.between`). It is
    the PMC ending, said by `ended`, not each member leaving it - and no other save logs a member leaving
    an office, which carries no PMC."""
    return row.change == What.LEFT and Kind(row.body_kind).is_office


def _window(since: datetime.date, until: datetime.date) -> tuple[datetime.datetime, datetime.datetime]:
    """From the midnight `since` begins to the one after `until`, in UTC."""
    if until < since:
        raise ValueError(f"a window cannot end ({until}) before it begins ({since})")
    if until >= datetime.date.max:
        raise ValueError("a window must end before the last day there is: it ends at the midnight after `until`")
    return _midnight(since), _midnight(until + datetime.timedelta(days=1))


async def _seeded() -> None:
    """The roster seeded on the first read ever, as every read of the record seeds it."""
    if not await store.is_seeded():
        async with store.LOCK:
            await feed.seed_if_needed()


def _changes(
    logged: Sequence[RosterChange],
    kinds: tuple[What, What],
    memberships: Sequence[Membership],
    placing: tuple[Sequence[datetime.datetime], tuple[datetime.datetime, datetime.datetime]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The role's changes placed in the window, and those that cannot be placed on either side of its edges,
    with the reading after which each was made."""
    readings, window = placing
    changes: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    for c in logged:
        if c.change not in kinds or _the_end(c):
            continue
        on = _dated(c, memberships)
        where, after = _placed(c, on, readings, window)
        if where == IN:
            changes.append({"change": c.change, "uid": c.uid, "on": on, "at": c.at.isoformat(), "source": c.source})
        elif where == UNPLACED:
            unplaced.append({"after": after.isoformat() if after is not None else None, "at": c.at.isoformat()})
    return changes, unplaced


def _history_placed(row: RosterHistory, window: _Span) -> str:
    """Whether a change from an older source is in the window, outside it, or cannot be placed on either side
    of an edge of it: on its day where the source gives one, and otherwise between the reading before it
    (`after`) and the first that shows it (`by`), as a change read from the files is placed."""
    if row.on is not None:
        return _on_day(row.on, window)
    return _between_readings(row.after, row.by, window)


def _dated_before(row: RosterHistory, moment: datetime.datetime) -> bool:
    return row.on is not None and _midnight(datetime.date.fromisoformat(row.on)) < moment


def _history(rows: Sequence[RosterHistory], window: _Span) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The changes from older sources placed in the window, and those that cannot be placed on either side of
    its edges."""
    changes: list[dict[str, Any]] = []
    unplaced: list[dict[str, Any]] = []
    for row in rows:
        where = _history_placed(row, window)
        after = row.after.isoformat() if row.after is not None else None
        if where == IN:
            changes.append(
                {
                    "change": row.change,
                    "uid": row.uid,
                    "on": row.on,
                    "at": row.by.isoformat(),
                    "after": after,
                    "source": row.source,
                    "evidence": row.evidence,
                }
            )
        elif where == UNPLACED:
            unplaced.append({"after": after, "at": row.by.isoformat()})
    return changes, unplaced


def _read_from(
    window: tuple[datetime.datetime, datetime.datetime], readings: Sequence[datetime.datetime]
) -> tuple[datetime.datetime, datetime.datetime]:
    """The log to read for a window: from its start to the first reading after its end, which reads in what
    was made round the roster on its last day - or to now, where none has been made since."""
    start, end = window
    return start, next((reading for reading in readings if reading > end), _FOREVER)


@dataclasses.dataclass(frozen=True)
class _Sources:
    """What a body's answer is made from: the readings of the files and the window, what the log holds of it,
    and what older sources hold of it."""

    readings: Sequence[datetime.datetime]
    window: _Span
    logged: Sequence[RosterChange]
    history: Sequence[RosterHistory]
    coverage: Sequence[RosterHistoryCoverage]
    observed: _Stretch | None
    """The log's stretch of the PMC; it covers no committers."""


def _counted(history: Sequence[RosterHistory], role: str, log_began: datetime.datetime) -> list[RosterHistory]:
    """The role's rows of older sources that count: those read by the time the log began, and those dated before it
    though read after - committee-info is often edited late, and the log read for a window before it began holds no
    copy of them."""
    return [row for row in history if row.role == role and (row.by <= log_began or _dated_before(row, log_began))]


def _not_said_again(
    logged: list[dict[str, Any]], history: Sequence[RosterHistory], log_began: datetime.datetime
) -> list[dict[str, Any]]:
    """The logged changes but the copies of rows read after the log began: logged by the reading that first showed
    each, placed by it they would land after the day the source gives, whatever the window."""
    late = {(row.change, row.uid): row.by for row in history if row.by > log_began}
    return [c for c in logged if datetime.datetime.fromisoformat(c["at"]) > late.get((c["change"], c["uid"]), _NEVER)]


def _of_role(role: str, body: Body, sources: _Sources) -> dict[str, Any]:
    memberships = body.pmc if role == "pmc" else body.committers or []
    logged, logged_unplaced = _changes(sources.logged, ROLES[role], memberships, (sources.readings, sources.window))
    # the older sources are counted up to where the log begins, so that nothing is said twice and what they
    # hold comes first; where the log covers no role - committers - up to now
    log_began = sources.observed.start if role == "pmc" and sources.observed is not None else _FOREVER
    history = _counted(sources.history, role, log_began)
    older, older_unplaced = _history(history, sources.window)
    logged = _not_said_again(logged, history, log_began)
    stretches = _backfilled([row for row in sources.coverage if row.role == role], log_began)
    if role == "pmc" and sources.observed is not None:
        stretches.append(sources.observed)
    return _role(stretches, sources.window, ([*older, *logged], [*older_unplaced, *logged_unplaced]))


async def document(body_id: str, since: datetime.date, until: datetime.date) -> dict[str, Any] | None:
    """The membership changes of the body whose id is `body_id` now - under every id it has had - made on the
    days from `since` to `until`, both included, in UTC (`_placed`); for each role, the stretch of time the
    log covers, whether it covers the window, and the changes that cannot be placed on either side of its
    edges; and the PMC's end, where it ended in the window. None where the roster has no such body, which an
    id the body had before is not. Seeds the roster on the first read ever, as every read of the record
    does."""
    window = _window(since, until)
    await _seeded()
    row = await service.get_roster_body(body_id)
    if row is None:
        return None
    body = Body.model_validate(row.document)
    readings = await service.get_roster_reading_times()
    ids = [*(former.id for former in body.former), body.id]
    logged = await service.get_body_changes(ids, *_read_from(window, readings))
    ends = [c for c in logged if _ended_as_a_pmc(c) and _placed(c, None, readings, window)[0] == IN]
    sources = _Sources(
        readings,
        window,
        logged,
        *await service.get_history(body.id),
        _observed(await _log_began(readings), readings),
    )
    # an office has neither a PMC nor committers - unless it was the PMC of its id in the window
    answered = not body.kind.is_office or bool(ends)
    answer: dict[str, Any] = {
        "id": body.id,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "ended": _ending(ends[-1], body) if ends else None,
    }
    for role in ROLES:
        answer[role] = _of_role(role, body, sources) if answered else None
    return answer
