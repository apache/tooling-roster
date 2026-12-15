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

"""What the roster says of itself on BAT's server status page, as an admin and BAT core ask it
(`GET /api/roster/status`), read as BAT's client reads it (`app.roster.wire.Status`): the page is BAT core's, and asks
the roster nothing else. What it made of each publication is in `tests/roster/test_roster_feed_consumption.py`; these
hold the rest of the answer."""

from __future__ import annotations

import datetime

import pytest

from app.roster import files, notices, wire
from app.roster import service as roster_service
from app.roster.tables import ChangeCursor, RosterChange


@pytest.fixture
async def admin(authenticated_client):
    return await authenticated_client("halldor", roles="admin")


async def _status(admin, including: int | None = None) -> wire.Status:
    """What the route answers, as BAT's client reads it."""
    asked = "" if including is None else f"?including={including}"
    answer = await admin.get(f"/api/roster/status{asked}")
    assert answer.status_code == 200, await answer.get_data(as_text=True)
    return wire.Status.model_validate(await answer.get_json())


async def _log(count: int) -> list[int]:
    """Log a committer joining Arbustum `count` times, as the roster would, and answer their ids."""
    rows = [
        RosterChange(body_id="arbustum", body_kind="pmc", body_name="Arbustum", change="committer-joined", uid=f"u{n}")
        for n in range(count)
    ]
    await roster_service.save_roster([], [], changes=rows)
    return [row.id or 0 for row in await roster_service.get_roster_changes()][-count:]


async def test_the_newest_changes_are_answered_newest_first_and_in_words(admin) -> None:
    ids = await _log(30)

    changes = (await _status(admin)).changes

    assert [change.id for change in changes] == ids[::-1][:24]
    assert (changes[0].body_name, changes[0].description) == ("Arbustum", "u29 became a committer")


@pytest.mark.parametrize(
    ("asked", "answered"),
    [
        pytest.param(1, 25, id="older than the newest: after them"),
        pytest.param(29, 24, id="among the newest: once"),
        pytest.param(None, 24, id="none asked for"),
    ],
)
async def test_the_change_asked_for_is_answered_however_old(admin, asked: int | None, answered: int) -> None:
    """The one the directory stopped at, which the rows waiting on it would otherwise show cut off."""
    ids = await _log(30)
    including = None if asked is None else ids[asked]

    changes = (await _status(admin, including)).changes

    assert len(changes) == answered
    assert len({change.id for change in changes}) == answered, "none twice"
    if including is not None:
        assert including in [change.id for change in changes]


async def test_a_change_asked_for_that_there_is_not_adds_nothing(admin) -> None:
    ids = await _log(3)

    changes = (await _status(admin, ids[-1] + 1000)).changes

    assert [change.id for change in changes] == ids[::-1]


async def test_how_far_the_notices_have_got_is_answered_from_their_own_place(admin) -> None:
    """The notices' place, and not another consumer's of the same log."""
    await roster_service.save_change_cursor(
        ChangeCursor(consumer=notices.CONSUMER, applied_through=3, stopped_at=4, detail="ConnectionError: down")
    )
    await roster_service.save_change_cursor(ChangeCursor(consumer="another", applied_through=9))

    answered = (await _status(admin)).notices

    assert answered == wire.Cursor(applied_through=3, stopped_at=4, detail="ConnectionError: down")


async def test_the_notices_never_having_read_are_at_the_start(admin) -> None:
    answered = (await _status(admin)).notices

    assert answered == wire.Cursor(applied_through=0, stopped_at=None, detail=None)


async def test_the_last_round_trip_is_answered_with_the_first_lines_of_each_diff(admin, monkeypatch) -> None:
    checked = datetime.datetime(2026, 11, 11, 3, 15, tzinfo=datetime.UTC)
    diff = [f"line {n}" for n in range(files.PREVIEW_LINES + 5)]
    monkeypatch.setattr(
        files._STATUS,
        "last",
        files.Drift(
            checked_at=checked,
            differences={"CI_TXT": diff},
            gaps=["a gap"],
            missing_people=["a person"],
            additions=["will add :established 2009-11 for brand"],
        ),
    )

    drift = (await _status(admin)).drift

    assert drift is not None
    assert drift.model_dump() == {
        "checked_at": checked,
        "differences": {"CI_TXT": {"preview": diff[: files.PREVIEW_LINES], "total": len(diff)}},
        "gaps": ["a gap"],
        "missing_people": ["a person"],
        "additions": ["will add :established 2009-11 for brand"],
    }


async def test_no_round_trip_yet_is_none(admin, monkeypatch) -> None:
    monkeypatch.setattr(files._STATUS, "last", None)

    assert (await _status(admin)).drift is None
