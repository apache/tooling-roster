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

"""Who joined and who left a body in a window of days (`app.roster.membership_log.document`), read as BAT's client
reads what `GET /api/roster/record/<id>/changes` answers (apache/tooling-agenda, app/roster/client.py,
`MembershipChanges`); and a change log kept over days, for a test to ask it of. What BAT's tests of the membership log
shared with the tests of history (tests/roster/test_roster_membership_log.py there)."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any, Final, Literal

import pydantic
import pytest
import time_machine

from app.roster import database, membership_log, store
from app.roster import service as roster_service
from app.roster.record import What  # noqa: TC001 - pydantic reads the annotations at runtime
from app.roster.tables import RosterChange, RosterReading

if TYPE_CHECKING:
    from collections.abc import Iterator

# --- the answer, as BAT's client reads it -----------------------------------------------------------


class MembershipChange(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    change: What
    uid: str
    on: str | None
    at: datetime.datetime
    source: str | None
    after: datetime.datetime | None = None
    evidence: str | None = None


class Unplaced(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    after: datetime.datetime | None
    at: datetime.datetime


class Gap(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore", populate_by_name=True)

    from_: datetime.datetime = pydantic.Field(alias="from")
    until: datetime.datetime


class Coverage(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    source: str
    covered_from: datetime.datetime
    covered_until: datetime.datetime
    gaps: tuple[Gap, ...] = ()


class RoleChanges(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    covered_from: datetime.datetime | None
    covered_until: datetime.datetime | None
    covered: bool
    changes: tuple[MembershipChange, ...]
    unplaced: tuple[Unplaced, ...] = ()
    coverage: tuple[Coverage, ...] = ()


class Ended(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    at: datetime.datetime
    how: Literal["attic", "merged", "office"]
    on: str | None


class MembershipChanges(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    id: str
    since: datetime.date
    until: datetime.date
    ended: Ended | None
    pmc: RoleChanges | None
    committers: RoleChanges | None


# --- the clock, and the log kept over days --------------------------------------------------------------

MEETING: Final = "2025-06-18"
"""The day the test resolutions are dated."""

_DAY: Final = datetime.timedelta(days=1)
_DAILY: Final = datetime.time(3, 15)
"""When the daily reading of the files runs (`tasks.check_roster_against_the_files`)."""

NOW: Final = datetime.datetime(2025, 7, 1, 12, tzinfo=datetime.UTC)
"""When every test here starts, on the wall clock the roster reads: it stamps the reading that seeds it with
the time it is made, and that reading lands among the ones a scenario places about `TODAY` - after today's
daily reading (`_DAILY`), as at noon. On the real clock, between midnight and 03:15 UTC it lands before that
reading, and is then the reading a change read in at 03:15 was made after. After the days the fixture's
resolutions and requests give, in June 2025."""
TODAY: Final = NOW.date()


@pytest.fixture(autouse=True)
def _the_clock_starts_at_noon() -> Iterator[None]:
    """Autouse in a module that imports it."""
    with time_machine.travel(NOW, tick=True):
        yield


def _at(day: datetime.date, time: datetime.time = datetime.time(12)) -> datetime.datetime:
    return datetime.datetime.combine(day, time, datetime.UTC)


async def _log_kept(began: datetime.date, through: datetime.date, *, missing: datetime.date | None = None) -> None:
    """The log as a roster seeded at noon on `began` keeps it: its first seed and its first change moved
    there, and a reading every day since - but on `missing` - to the one after `through`, which a test can
    only write ahead of time. Every test seeds the roster today, so without it nothing is covered. Call it
    before anything is logged: the log's first change is the first by id."""
    first = await roster_service.get_first_roster_event("seed")
    assert first is not None, "the roster was never seeded"
    first.at = _at(began)
    async with database.session() as session:
        await session.merge(first)
        session.add(RosterChange(body_id="gallet", body_kind="pmc", body_name="Gallet", change="chair", at=_at(began)))
        day = began
        while day <= through + _DAY:
            if day != missing:
                session.add(RosterReading(source="reread", at=_at(day, _DAILY)))
            day += _DAY
        await session.commit()


def _logged(role: RoleChanges | None) -> list[tuple[str, str, str | None, str | None]]:
    assert role is not None, "not answered for this body"
    return [(str(change.change), change.uid, change.on, change.source) for change in role.changes]


async def _on(body_id: str, since: datetime.date, until: datetime.date | None = None) -> MembershipChanges:
    """What the route answers for the window, as BAT's client reads it."""
    found = await membership_log.document(body_id, since, until or since)
    assert found is not None, f"the roster has no body '{body_id}'"
    return MembershipChanges.model_validate(found)


async def _seeded(authenticated_client: Any) -> Any:
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.get("/api/roster/record/arbustum")).status_code == 200, "the first read seeds the roster"
    return secretary


async def _saved(roster: store.Roster, body_id: str, summary: str, *, removed: list[str] | None = None) -> None:
    await store.save(roster, [store.Change(body_id, summary)], store.Provenance("feed"), removed=removed or [])
