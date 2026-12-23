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

"""What the roster reads and writes in its own database (`app.roster.database`): the record, its history,
its changes and its consumers' places in them, its own place in the board records feed, and what it read
back from committee-info. The invitations keep their own queries, in `app.roster.invitations`."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Final

import sqlmodel
from sqlmodel import col

from app import read_only
from app.roster import database
from app.roster.record import What
from app.roster.tables import (
    ChangeCursor,
    ConsumptionState,
    FeedConsumption,
    RosterBody,
    RosterChange,
    RosterEvent,
    RosterHistory,
    RosterHistoryCoverage,
    RosterLayout,
    RosterReadback,
    RosterReading,
    SystemBanner,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

    from app.db.engine import Session


# --- the record (docs/roster.md) ----------------------------------------------------------


async def get_roster_bodies() -> Sequence[RosterBody]:
    async with database.session() as session:
        statement = sqlmodel.select(RosterBody).order_by(col(RosterBody.id))
        return (await session.execute(statement)).scalars().all()


async def get_current_roster_bodies(kinds: Iterable[str]) -> Sequence[RosterBody]:
    """The current bodies of these kinds, by the row's copies of `kind` and `current`: the documents of the
    others - a PMC's, the largest - are not read."""
    async with database.session() as session:
        statement = (
            sqlmodel.select(RosterBody)
            .where(col(RosterBody.current), col(RosterBody.kind).in_(list(kinds)))
            .order_by(col(RosterBody.id))
        )
        return (await session.execute(statement)).scalars().all()


async def get_roster_layout(name: str) -> RosterLayout | None:
    async with database.session() as session:
        return await session.get(RosterLayout, name)


HISTORY_ROLES: Final[dict[str, tuple[What, What]]] = {
    "pmc": (What.JOINED, What.LEFT),
    "committers": (What.COMMITTER_JOINED, What.COMMITTER_LEFT),
}
"""Each role a body's history is kept for, as a body's document names it, and the changes that join and leave it."""


async def save_roster(
    bodies: Iterable[RosterBody],
    events: Iterable[RosterEvent],
    *,
    removed: Iterable[str] = (),
    layout: RosterLayout | None = None,
    changes: Iterable[RosterChange] = (),
) -> None:
    """Write changed documents, the events that changed them, what changed in them for the roster's
    consumers, and a layout, in one transaction.

    `removed` is the ids a body no longer has - a rename moves a document rather than editing it, and the
    body's history from older sources moves with it (`_history_renamed`).
    """
    logged = list(changes)
    async with database.session() as session:
        for body_id in removed:
            existing = await session.get(RosterBody, body_id)
            if existing is not None:
                await session.delete(existing)
        for body in bodies:
            await session.merge(body)
        session.add_all(list(events))
        session.add_all(logged)
        for change in logged:
            if change.change == What.RENAMED and change.detail:
                await _history_renamed(session, change.detail, change.body_id)
        if layout is not None:
            await session.merge(layout)
        await session.commit()


async def get_roster_events(body_id: str | None = None) -> Sequence[RosterEvent]:
    async with database.session() as session:
        statement = sqlmodel.select(RosterEvent)
        if body_id is not None:
            statement = statement.where(RosterEvent.body_id == body_id)
        return (await session.execute(statement.order_by(col(RosterEvent.id)))).scalars().all()


async def get_first_roster_event(source: str) -> RosterEvent | None:
    """The first event from `source` - for `seed`, the roster's first reading of the files: where its log of
    what changed in them starts."""
    async with database.session() as session:
        statement = sqlmodel.select(RosterEvent).where(RosterEvent.source == source).order_by(col(RosterEvent.id))
        return (await session.execute(statement.limit(1))).scalars().first()


async def get_body_events(ids: Sequence[str]) -> list[RosterEvent]:
    """Every event of one body, under each id it has had - `ids`, in the order it had them - in the order
    they were written: by id, since two written in one instant would tie on `at`.

    The body held each id for a stretch, which ends at its first event under the next one: the rename,
    logged there. So each stretch takes what was written under its id while the body held it - an id the
    body left may be another body's afterwards, and one it came back to (Boyau to Causeway and back) is
    read once, for each time it was the body's."""
    under: dict[str, Sequence[RosterEvent]] = {}
    async with database.session() as session:
        for body_id in dict.fromkeys(ids):
            statement = sqlmodel.select(RosterEvent).where(RosterEvent.body_id == body_id).order_by(col(RosterEvent.id))
            under[body_id] = (await session.execute(statement)).scalars().all()
    found = {
        event.id: event
        for held, start, end in _stretches(ids, under)
        for event in under[held]
        if event.id is not None and (start is None or event.id >= start) and (end is None or event.id < end)
    }
    return sorted(found.values(), key=lambda event: event.id or 0)


async def get_roster_body(body_id: str) -> RosterBody | None:
    async with database.session() as session:
        return await session.get(RosterBody, body_id)


def _stretches(
    ids: Sequence[str], under: Mapping[str, Sequence[RosterEvent]]
) -> list[tuple[str, int | None, int | None]]:
    """Each id in the order the body held it, with the first event id of its stretch and the first of the
    next - None at either end, where the stretch is open."""
    stretches: list[tuple[str, int | None, int | None]] = []
    start: int | None = None
    for held, following in zip(ids, [*ids[1:], None], strict=True):
        end = None if following is None else _first_after(under[following], start)
        stretches.append((held, start, end))
        start = end
    return stretches


def _first_after(events: Sequence[RosterEvent], after: int | None) -> int | None:
    return min((e.id for e in events if e.id is not None and (after is None or e.id > after)), default=None)


# --- the roster's changes, and its own consumers' places in them ----------------------------------


async def get_roster_changes(after: int = 0, limit: int | None = None) -> Sequence[RosterChange]:
    """Every change after the one with id `after`, in the order the roster made them; the first `limit`, if given."""
    async with database.session() as session:
        statement = sqlmodel.select(RosterChange).where(col(RosterChange.id) > after).limit(limit)
        return (await session.execute(statement.order_by(col(RosterChange.id)))).scalars().all()


async def get_body_changes(
    ids: Sequence[str], since: datetime.datetime, until: datetime.datetime
) -> list[RosterChange]:
    """The changes logged of one body, under each id it has had - `ids`, in the order it had them - made at
    `since` or later and before `until`, in the order the roster made them.

    The body held each id from the change that renamed it there - a `renamed` row under that id whose
    `detail` is the id before - until the one that renamed it on. An id it came to with no such row, it
    held before the log began, or since it was established: what is under it before then, back to where
    another body was renamed away from it, is the body's own. An id held before the log began and left
    without a logged rename holds none of the body's changes: what the log has under it is another
    body's, which took the id afterwards. Cut to the window only once read: where a stretch begins and
    ends may lie outside it."""
    held = list(dict.fromkeys(ids))
    async with database.session() as session:
        statement = sqlmodel.select(RosterChange).where(col(RosterChange.body_id).in_(held))
        rows = (await session.execute(statement.order_by(col(RosterChange.id)))).scalars().all()
        renamed = sqlmodel.select(RosterChange).where(
            RosterChange.change == What.RENAMED, col(RosterChange.detail).in_(held)
        )
        left = (await session.execute(renamed)).scalars().all()
    found: list[RosterChange] = []
    end: int | None = None
    for position in range(len(ids) - 1, -1, -1):
        previous = ids[position - 1] if position else None
        start = _renamed_to(rows, ids[position], previous, end)
        floor = start if start is not None else _renamed_from(left, ids[position], end)
        found += [r for r in rows if r.body_id == ids[position] and _between(r.id, floor, end)]
        if start is None:
            break
        end = start
    return sorted((r for r in found if since <= r.at < until), key=lambda r: r.id or 0)


def _between(row_id: int | None, start: int | None, end: int | None) -> bool:
    return row_id is not None and (start is None or row_id >= start) and (end is None or row_id < end)


def _renamed_to(rows: Sequence[RosterChange], held: str, previous: str | None, before: int | None) -> int | None:
    """The last rename onto `held` from `previous` before the row `before`: where the body's stretch under
    `held` begins. None where no logged rename brought it there."""
    renames = [r for r in rows if r.body_id == held and r.change == What.RENAMED and r.detail == previous]
    return _last_before(renames, before) if previous is not None else None


def _renamed_from(renames: Sequence[RosterChange], held: str, before: int | None) -> int | None:
    """Just after the last rename away from `held` before the row `before`: another body's leaving the id,
    which nothing under it before belongs to this one."""
    last = _last_before([r for r in renames if r.detail == held], before)
    return None if last is None else last + 1


def _last_before(rows: Sequence[RosterChange], before: int | None) -> int | None:
    return max((r.id for r in rows if r.id is not None and (before is None or r.id < before)), default=None)


async def record_roster_reading(source: str) -> None:
    """A reading of committee-info that succeeded, now: `seed` for the first, `reread` for one since."""
    async with database.session() as session:
        session.add(RosterReading(source=source))
        await session.commit()


async def get_roster_reading_times() -> list[datetime.datetime]:
    """When each reading of committee-info that succeeded was made, oldest first: one a day, give or take."""
    async with database.session() as session:
        statement = sqlmodel.select(RosterReading).order_by(col(RosterReading.at))
        return [reading.at for reading in (await session.execute(statement)).scalars().all()]


async def _history_renamed(session: Session, old: str, new: str) -> None:
    """Move a body's history from older sources to the id it was renamed to. Whatever is under that id already
    is no current body's - two bodies never hold one id at once - and goes first."""
    for table in (RosterHistory, RosterHistoryCoverage):
        await session.execute(sqlmodel.delete(table).where(col(table.body_id) == new))
        await session.execute(sqlmodel.update(table).where(col(table.body_id) == old).values(body_id=new))


def _aware(value: datetime.datetime | None, where: str) -> None:
    if value is not None and value.tzinfo is None:
        raise ValueError(f"{where} has no timezone: {value.isoformat()}")


def _checked(coverage: RosterHistoryCoverage, rows: Sequence[RosterHistory]) -> None:
    """Refuse a history that `membership_log` could not read back: a role or a change it has no word for, a time
    with no timezone, a day that is not one, or a stretch that ends before it begins."""
    _checked_coverage(coverage)
    for row in rows:
        _checked_row(coverage, row)


def _checked_coverage(coverage: RosterHistoryCoverage) -> None:
    key = (coverage.body_id, coverage.role, coverage.source)
    if coverage.role not in HISTORY_ROLES:
        raise ValueError(f"history of {key}: no role {coverage.role!r}")
    _aware(coverage.covered_from, f"history of {key}: covered_from")
    _aware(coverage.covered_until, f"history of {key}: covered_until")
    if coverage.covered_until < coverage.covered_from:
        raise ValueError(f"history of {key} ends before it begins")
    for gap in coverage.gaps:
        try:
            begins, ends = (datetime.datetime.fromisoformat(gap[edge]) for edge in ("from", "until"))
        except (KeyError, ValueError) as error:
            raise ValueError(f"history of {key}: a gap is no from and until: {gap!r}") from error
        _aware(begins, f"history of {key}: a gap")
        _aware(ends, f"history of {key}: a gap")
        if ends < begins:
            raise ValueError(f"history of {key}: a gap ends before it begins")


def _checked_row(coverage: RosterHistoryCoverage, row: RosterHistory) -> None:
    key = (coverage.body_id, coverage.role, coverage.source)
    if (row.body_id, row.role, row.source) != key:
        raise ValueError(f"history of {row.body_id}, {row.role}, {row.source} given as {key}")
    if row.change not in HISTORY_ROLES[coverage.role]:
        raise ValueError(f"history of {key}: {row.uid} {row.change}, which is no change of the role")
    _aware(row.by, f"history of {key}: {row.uid}'s by")
    _aware(row.after, f"history of {key}: {row.uid}'s after")
    if row.on is not None:
        try:
            datetime.date.fromisoformat(row.on)
        except ValueError as error:
            raise ValueError(f"history of {key}: {row.uid}'s on is no day: {row.on!r}") from error


async def replace_history(histories: Iterable[tuple[RosterHistoryCoverage, Sequence[RosterHistory]]]) -> None:
    """For each body, role and source a coverage row names, its history from that source: the rows and the
    coverage it had replaced with these, all in one transaction, so that a backfill can be run again. Each
    row is under the body's id in the record now, and is moved along by a later rename (`save_roster`).
    What `membership_log` could not read back is refused (`_checked`), and nothing is written. Nothing is
    logged in `RosterChange`, which is consumed: history is answered, never carried out or announced."""
    async with database.session() as session:
        for coverage, rows in histories:
            _checked(coverage, rows)
            # in UTC, as every other time the roster keeps: the digest names a gap by its day
            coverage.gaps = [
                {
                    edge: datetime.datetime.fromisoformat(gap[edge]).astimezone(datetime.UTC).isoformat()
                    for edge in ("from", "until")
                }
                for gap in coverage.gaps
            ]
            for table in (RosterHistory, RosterHistoryCoverage):
                await session.execute(
                    sqlmodel.delete(table).where(
                        col(table.body_id) == coverage.body_id,
                        col(table.role) == coverage.role,
                        col(table.source) == coverage.source,
                    )
                )
            session.add(coverage)
            session.add_all(rows)
        await session.commit()


async def get_history(body_id: str) -> tuple[Sequence[RosterHistory], Sequence[RosterHistoryCoverage]]:
    """The history older sources hold of a body, under its id now, in the order it happened in, and each
    source's coverage of it, oldest first."""
    async with database.session() as session:
        rows = sqlmodel.select(RosterHistory).where(RosterHistory.body_id == body_id)
        coverage = sqlmodel.select(RosterHistoryCoverage).where(RosterHistoryCoverage.body_id == body_id)
        return (
            (await session.execute(rows.order_by(col(RosterHistory.by), col(RosterHistory.id)))).scalars().all(),
            (await session.execute(coverage.order_by(col(RosterHistoryCoverage.covered_from)))).scalars().all(),
        )


async def get_latest_roster_changes(limit: int) -> Sequence[RosterChange]:
    async with database.session() as session:
        statement = sqlmodel.select(RosterChange).order_by(col(RosterChange.id).desc()).limit(limit)
        return (await session.execute(statement)).scalars().all()


async def get_roster_change(change_id: int) -> RosterChange | None:
    async with database.session() as session:
        return await session.get(RosterChange, change_id)


async def get_change_cursor(consumer: str) -> ChangeCursor:
    """Where `consumer` is in the roster's changes - at the start, where it has never read them."""
    async with database.session() as session:
        return await session.get(ChangeCursor, consumer) or ChangeCursor(consumer=consumer)


async def save_change_cursor(cursor: ChangeCursor) -> None:
    cursor.at = datetime.datetime.now(datetime.UTC)
    async with database.session() as session:
        await session.merge(cursor)
        await session.commit()


# --- what the roster read back from committee-info ------------------------------------------------


async def save_roster_readbacks(rows: Sequence[RosterReadback]) -> None:
    if not rows:
        return
    async with database.session() as session:
        session.add_all(rows)
        await session.commit()


async def get_roster_readbacks_since(since: datetime.datetime) -> Sequence[RosterReadback]:
    """What was read back since `since`."""
    async with database.session() as session:
        statement = sqlmodel.select(RosterReadback).where(col(RosterReadback.at) >= since)
        return (await session.execute(statement)).scalars().all()


async def update_roster_readbacks(rows: Sequence[RosterReadback]) -> None:
    """Each row as given, over the one of its id."""
    if not rows:
        return
    async with database.session() as session:
        for row in rows:
            await session.merge(row)
        await session.commit()


async def get_roster_readbacks(limit: int) -> Sequence[RosterReadback]:
    """What the roster read back from committee-info that only the board decides, newest first."""
    async with database.session() as session:
        statement = sqlmodel.select(RosterReadback).order_by(col(RosterReadback.id).desc()).limit(limit)
        return (await session.execute(statement)).scalars().all()


# --- the roster's place in the board records feed (docs/board-records-feed.md) ----------------------


async def get_feed_consumptions(consumer: str | None = None) -> Sequence[FeedConsumption]:
    async with database.session() as session:
        statement = sqlmodel.select(FeedConsumption)
        if consumer is not None:
            statement = statement.where(FeedConsumption.consumer == consumer)
        statement = statement.order_by(col(FeedConsumption.agenda_id), col(FeedConsumption.sequence))
        return (await session.execute(statement)).scalars().all()


async def record_feed_consumption(
    consumer: str, agenda_id: str, sequence: int, state: ConsumptionState, detail: str | None = None
) -> None:
    """Record what a consumer made of one publication, replacing an earlier attempt. Not while the roster is
    read-only: a catch-up the switch meets half way stops there, its place as it was (`read_only.held`)."""
    await read_only.refuse_to_write()
    async with database.session() as session:
        statement = sqlmodel.select(FeedConsumption).where(
            FeedConsumption.consumer == consumer,
            FeedConsumption.agenda_id == agenda_id,
            FeedConsumption.sequence == sequence,
        )
        consumption = (await session.execute(statement)).scalars().one_or_none()
        if consumption is None:
            session.add(
                FeedConsumption(consumer=consumer, agenda_id=agenda_id, sequence=sequence, state=state, detail=detail)
            )
        else:
            consumption.state = state
            consumption.detail = detail
            consumption.ran_at = datetime.datetime.now(datetime.UTC)
        await session.commit()


async def rekey_feed_consumptions(old_agenda_id: str, new_agenda_id: str) -> None:
    """Move every consumption of a meeting to the id it has after it was rescheduled, as BAT core moves the
    meeting's publications (`app.db.service.rekey_agenda`): the same publication, under its new id."""
    async with database.session() as session:
        await session.execute(
            sqlmodel.update(FeedConsumption)
            .where(col(FeedConsumption.agenda_id) == old_agenda_id)
            .values(agenda_id=new_agenda_id)
        )
        await session.commit()


# --- the banner, and the read-only switch (`app.read_only`) ---------------------------------


async def get_system_banner() -> SystemBanner | None:
    """The banner in force: the newest row, or None where no admin has set one."""
    async with database.session() as session:
        statement = sqlmodel.select(SystemBanner).order_by(col(SystemBanner.id).desc()).limit(1)
        return (await session.execute(statement)).scalars().one_or_none()


async def get_system_banner_history(limit: int = 20) -> list[SystemBanner]:
    """The messages set before, newest first, each once - the newest row that said it - for an admin to use again.
    An empty message is a clear, and nothing to use again."""
    async with database.session() as session:
        newest = (
            sqlmodel.select(sqlmodel.func.max(SystemBanner.id))
            .where(SystemBanner.message != "")
            .group_by(col(SystemBanner.message))
        )
        statement = (
            sqlmodel.select(SystemBanner).where(col(SystemBanner.id).in_(newest)).order_by(col(SystemBanner.id).desc())
        )
        return list((await session.execute(statement.limit(limit))).scalars().all())


async def get_system_banner_by_id(banner_id: int) -> SystemBanner | None:
    async with database.session() as session:
        return await session.get(SystemBanner, banner_id)


async def set_system_banner(message: str, read_only: bool, set_by: str) -> None:
    """Put a banner in force, as a new row. An empty message with `read_only` off clears it."""
    async with database.session() as session:
        session.add(SystemBanner(message=message, read_only=read_only, set_by=set_by))
        await session.commit()
