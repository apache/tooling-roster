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

"""What the roster answers of a body's members over time: the day each joined, in the record, and
who joined and who left in a window of days, from the roster's change log - with whether the log covers
the window, since a window it does not cover is not one in which nothing changed."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any

import pytest
import sqlmodel

from app import config
from app.roster import changes, database, feed, membership_log, reporter, store
from app.roster import service as roster_service
from app.roster.record import BEFORE_TRACKING, Former
from app.roster.tables import RosterChange, RosterReading
from app.roster.working_copy import File
from tests.roster.membership import (
    _DAILY,
    _DAY,
    MEETING,
    TODAY,
    _at,
    _log_kept,
    _logged,
    _on,
    _saved,
    _seeded,
    _the_clock_starts_at_noon,  # noqa: F401 - an autouse fixture, which pytest finds by its name
)
from tests.roster.round_the_roster import committee_info  # noqa: F401 - a fixture, which pytest finds by its name

if TYPE_CHECKING:
    from tests.roster.round_the_roster import CommitteeInfoCopy

_SINCE_MEETING = datetime.date.fromisoformat(MEETING)
"""From the day the test resolutions are dated: a change the record dates is placed on that day."""

_ARBUSTUM_PMC = "    Brian Torphic              <bt@example.org>                 [2001-01-01]\n"
_SVETLANA = "    Svetlana Platanić          <svetlana@example.org>           [2025-06-01]\n"


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published, for the first read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


def _boyau_taken_over() -> dict[str, Any]:
    """One meeting's record: Boyau's PMC ended, and the office that takes over its work established under its id."""
    return {
        "meeting": MEETING,
        "sequence": 1,
        "decisions": [
            {
                "title": "Establish the Office of Vice President, Boyau and Terminate the Apache Boyau Project "
                "Management Committee",
                "actions": [
                    {
                        "verb": "terminate",
                        "project": "boyau",
                        "name": "Boyau",
                        "destination": {"kind": "office", "project": "boyau"},
                    },
                    {"verb": "establish-office", "project": "boyau", "name": "Boyau", "holder": "jgenender"},
                ],
            }
        ],
        "appointments": [],
    }


async def _import(authenticated_client: Any, monkeypatch: Any, committers: dict[str, Any]) -> None:
    admin = await authenticated_client("halldor", roles="admin")

    async def fetched() -> tuple[dict[str, Any], dict[str, Any]]:
        return committers, {}

    monkeypatch.setattr(reporter, "fetch", fetched)
    response = await admin.post("/api/roster/import-reporter")
    assert response.status_code == 200, await response.get_data(as_text=True)


# --- the day each joined ------------------------------------------------------------------------


async def test_a_committer_imported_joined_before_tracking_and_one_added_through_the_api_on_its_day(
    authenticated_client, monkeypatch
) -> None:
    """As the record's document says, which is what `GET /api/roster/record/<id>` answers."""
    await _import(authenticated_client, monkeypatch, {"arbustum": {"newbie": ["New", 0]}})
    secretary = await authenticated_client("dle", roles="secretary")
    added = await secretary.post("/api/roster/record/boyau/committers", json={"uid": "jorn", "joined": "2025-06-20"})
    assert added.status_code == 200

    found = (await store.load()).bodies

    assert [(m.uid, m.joined) for m in found["arbustum"].committers or ()] == [("newbie", BEFORE_TRACKING)]
    assert [(m.uid, m.joined) for m in found["boyau"].committers or ()] == [("jorn", "2025-06-20")]
    for body_id in ("arbustum", "boyau"):
        document = await (await secretary.get(f"/api/roster/record/{body_id}")).get_json()
        assert [(m.uid, m.joined) for m in found[body_id].committers or ()] == [
            (m["uid"], m.get("joined")) for m in document["committers"]
        ], "what the route answers"


# --- who joined and who left in a window --------------------------------------------------------


async def test_a_member_the_files_drop_is_logged_as_leaving_in_the_window_it_was_read_back_in(
    committee_info: CommitteeInfoCopy,  # noqa: F811 - the fixture imported above
) -> None:
    """An edit made round the roster - by Whimsy, by hand - is logged when the roster reads it back, and
    that is the day it is answered on - `until` included. Its day is the record's where the record has one:
    the files date a joining. A member they drop is gone from the record, and neither change is dated then."""
    files = committee_info
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today)
    # read moments ago, so that what is read in next was made after it, today
    await _readings(datetime.datetime.now(datetime.UTC) - datetime.timedelta(seconds=1))
    files.edit_round_the_roster(File.CI_TXT, _ARBUSTUM_PMC, _ARBUSTUM_PMC + _SVETLANA)
    await feed.reread()
    joined = await _on("arbustum", datetime.date(2025, 6, 1), today)  # placed on the day the files give
    files.edit_round_the_roster(File.CI_TXT, _SVETLANA, "")
    await feed.reread()

    found = await _on("arbustum", today - 3 * _DAY, today)
    before = await _on("arbustum", today - 9 * _DAY, today - _DAY)

    assert _logged(joined.pmc) == [("joined", "svetlana", "2025-06-01", "seed")]
    assert found.pmc is not None and found.pmc.covered
    assert _logged(found.pmc) == [("joined", "svetlana", None, "seed"), ("left", "svetlana", None, "seed")]
    assert before.pmc is not None and before.pmc.covered
    assert before.pmc.changes == (), "read back today, so not in a window that ends yesterday"


async def test_a_renamed_body_keeps_what_was_logged_under_the_id_it_had(authenticated_client) -> None:
    secretary = await _seeded(authenticated_client)
    added = await secretary.post("/api/roster/record/boyau/committers", json={"uid": "jorn", "joined": "2025-06-20"})
    assert added.status_code == 200
    async with store.LOCK:
        roster = await store.load()
        changes.rename(roster.bodies, previous="boyau", project="causeway", name="Causeway", on=MEETING)
        await _saved(roster, "causeway", "renamed from Boyau", removed=["boyau"])

    found = await _on("causeway", _SINCE_MEETING, TODAY)

    assert found.id == "causeway"
    assert _logged(found.committers) == [("committer-joined", "jorn", "2025-06-20", "api")]
    assert await membership_log.document("boyau", TODAY, TODAY) is None, "an id the body left is no body's now"


async def test_an_id_a_renamed_body_left_and_another_took_lends_neither_the_other_s_changes(
    authenticated_client,
) -> None:
    secretary = await _seeded(authenticated_client)
    added = await secretary.post("/api/roster/record/boyau/committers", json={"uid": "jorn", "joined": "2025-06-20"})
    assert added.status_code == 200
    async with store.LOCK:
        roster = await store.load()
        changes.rename(roster.bodies, previous="boyau", project="causeway", name="Causeway", on=MEETING)
        await _saved(roster, "causeway", "renamed from Boyau", removed=["boyau"])
        establishment = changes.Establishment(project="boyau", name="Boyau", chair="stranger", members=["stranger"])
        assert changes.establish(roster.bodies, establishment, MEETING)
        await _saved(roster, "boyau", "a different body, established anew")

    renamed = await _on("causeway", _SINCE_MEETING, TODAY)
    anew = await _on("boyau", _SINCE_MEETING, TODAY)

    assert [uid for _, uid, _, _ in _logged(renamed.pmc)] == [], "the new Boyau's PMC is not Causeway's"
    assert [uid for _, uid, _, _ in _logged(renamed.committers)] == ["jorn"]
    assert [uid for _, uid, _, _ in _logged(anew.pmc)] == ["stranger"]
    assert _logged(anew.committers) == [], "the old Boyau's committer is not the new one's"


async def test_an_id_a_body_had_before_the_log_began_lends_it_nothing_logged_under_it_since(
    authenticated_client,
) -> None:
    """The files name a previous name the roster never saw the body leave: whatever the log has under it is a
    body that took the id afterwards."""
    await _seeded(authenticated_client)
    async with store.LOCK:
        roster = await store.load()
        roster.bodies["boyau"].former = [Former(id="oldboyau", name="Old Boyau")]
        establishment = changes.Establishment(
            project="oldboyau", name="Oldboyau", chair="stranger", members=["stranger"]
        )
        assert changes.establish(roster.bodies, establishment, MEETING)
        await _saved(roster, "oldboyau", "established under the id Boyau once had")
        await _saved(roster, "boyau", "its previous name, as the files say it")

    found = await _on("boyau", _SINCE_MEETING, TODAY)

    assert [uid for _, uid, _, _ in _logged((await _on("oldboyau", _SINCE_MEETING, TODAY)).pmc)] == ["stranger"]
    assert _logged(found.pmc) == []


async def test_a_pmc_sent_to_the_attic_ended_and_lists_nobody_as_having_left(authenticated_client) -> None:
    """Its PMC is the PMC it had when it ended, not a PMC everybody left."""
    await _seeded(authenticated_client)
    async with store.LOCK:
        roster = await store.load()
        assert changes.terminate(roster.bodies, project="arbustum", on=MEETING)
        await _saved(roster, "arbustum", "retired")

    found = await _on("arbustum", TODAY)

    assert found.ended is not None and (found.ended.how, found.ended.on) == ("attic", MEETING)
    assert _logged(found.pmc) == []


async def test_a_pmc_made_an_office_ended_and_lists_nobody_as_having_left(authenticated_client) -> None:
    """The log has each member leaving, under the office's kind, for the directory to act on: to a reader of
    the PMC's history that is how it ended, not who left it. A window after it has no PMC to answer."""
    await _seeded(authenticated_client)
    async with store.LOCK:
        roster = await store.load()
        made, _, refused = feed.apply_document(roster, _boyau_taken_over())
        assert refused == []
        await store.save(roster, made, store.Provenance("feed"))
    logged = [(c.change, c.uid) for c in await roster_service.get_roster_changes() if c.body_id == "boyau"]
    assert ("left", "zulalila") in logged, "the conversion logged no member leaving, so this says nothing"

    found = await _on("boyau", TODAY)
    later = await _on("boyau", TODAY + _DAY)

    assert found.ended is not None and (found.ended.how, found.ended.on) == ("office", MEETING)
    assert _logged(found.pmc) == []
    assert (later.ended, later.pmc, later.committers) == (None, None, None)


async def test_an_import_of_reporters_history_logs_nobody_as_joining(authenticated_client, monkeypatch) -> None:
    """What it fills in is the record catching up on the past, not a change made in the window."""
    await _import(authenticated_client, monkeypatch, {"arbustum": {"newbie": ["New", 0], "other": ["O", 1750464000]}})
    imported = (await store.load()).bodies["arbustum"].committers
    assert [m.uid for m in imported or []] == ["newbie", "other"], "nothing imported, so this says nothing"

    found = await _on("arbustum", TODAY)

    assert _logged(found.committers) == []
    assert _logged(found.pmc) == []


# --- whether the log covers the window ----------------------------------------------------------


async def test_a_window_that_begins_before_the_log_does_is_not_covered(authenticated_client) -> None:
    """The log starts at the roster's first reading of the files, part way through its day - or at its first
    change, where that is later: the log was added after the roster, and its first row is the earliest it is
    known to have been kept. Committers are covered by no source yet."""
    await _seeded(authenticated_client)
    began = TODAY - 20 * _DAY
    await _log_kept(began, through=TODAY)
    first = await roster_service.get_first_roster_event("seed")
    assert first is not None
    first.at = _at(began - 30 * _DAY)
    async with database.session() as session:
        await session.merge(first)
        await session.commit()

    earlier, that_day, after = [await _on("arbustum", day) for day in (began - 5 * _DAY, began, began + _DAY)]

    assert earlier.pmc is not None and that_day.pmc is not None and after.pmc is not None
    assert (earlier.pmc.covered_from, after.pmc.covered_from) == (_at(began), _at(began)), "the later of the two"
    assert (earlier.pmc.covered, that_day.pmc.covered, after.pmc.covered) == (False, False, True)
    assert after.committers is not None
    assert (after.committers.covered_from, after.committers.covered) == (None, False)


async def test_a_window_the_roster_has_not_read_to_the_end_of_is_not_covered(authenticated_client) -> None:
    """Today's changes made round the roster are read tomorrow: a window that ends today, or later, is not
    covered until the reading after its end."""
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today - _DAY)

    yesterday, to_today, to_come = [
        await _on("arbustum", today - _DAY, until) for until in (today - _DAY, today, today + 30 * _DAY)
    ]

    assert yesterday.pmc is not None and to_today.pmc is not None and to_come.pmc is not None
    assert (yesterday.pmc.covered, to_today.pmc.covered, to_come.pmc.covered) == (True, False, False)
    assert to_today.pmc.covered_until is not None and to_today.pmc.covered_until.date() == today, "read today"


async def test_a_window_the_readings_lapsed_in_is_not_covered(authenticated_client) -> None:
    """A day without a reading - the files unreadable, BAT down - and a change made round the roster then is
    logged at the next reading, in a later window than the one it was made in: neither the window across the
    lapse is covered, nor one that begins before the reading that ended it."""
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today, missing=today - 5 * _DAY)

    across, after, since = [
        await _on("arbustum", since, today) for since in (today - 7 * _DAY, today - 4 * _DAY, today - 3 * _DAY)
    ]

    assert across.pmc is not None and after.pmc is not None and since.pmc is not None
    assert (across.pmc.covered, after.pmc.covered, since.pmc.covered) == (False, False, True)


async def test_an_unseeded_roster_is_seeded_by_the_first_read(running_app) -> None:
    """As every read of the record is: no body would otherwise be every body."""
    async with running_app.app_context():
        assert not await store.is_seeded()

        found = await membership_log.document("arbustum", TODAY, TODAY)

        assert found is not None and found["id"] == "arbustum"
        assert await store.is_seeded()


async def test_no_such_body_is_none_and_a_window_that_cannot_be_is_refused(authenticated_client) -> None:
    await _seeded(authenticated_client)
    today = TODAY

    assert await membership_log.document("nonesuch", today, today) is None
    with pytest.raises(ValueError, match="cannot end"):
        await membership_log.document("arbustum", today, today - _DAY)
    with pytest.raises(ValueError, match="last day there is"):
        await membership_log.document("arbustum", today, datetime.date.max)


async def test_an_office_has_no_pmc_to_answer(authenticated_client) -> None:
    await _seeded(authenticated_client)
    office = next(body for body in (await store.load()).bodies.values() if body.kind.is_office and body.current)

    found = await _on(office.id, TODAY)

    assert (found.pmc, found.committers) == (None, None)


async def test_the_first_reading_and_each_one_since_are_recorded(running_app) -> None:
    async with running_app.app_context():
        await membership_log.document("arbustum", TODAY, TODAY)
        await feed.reread()

        async with database.session() as session:
            readings = (await session.execute(sqlmodel.select(RosterReading))).scalars().all()

    assert [reading.source for reading in readings] == ["seed", "reread"]


# --- when a change read from the files was made ----------------------------------------------------


async def _readings(*at: datetime.datetime) -> None:
    async with database.session() as session:
        for when in at:
            session.add(RosterReading(source="reread", at=when))
        await session.commit()


async def _read_in(
    uid: str, at: datetime.datetime, *, change: str = "left", source: str = "seed", body_id: str = "arbustum"
) -> None:
    """A change to `body_id` the roster logged at `at` - read from the files where `source` is `seed`, by a
    reading recorded a second later - as `feed.reread` logs one an edit made round the roster brings."""
    async with database.session() as session:
        session.add(
            RosterChange(
                body_id=body_id, body_kind="pmc", body_name="Arbustum", change=change, uid=uid, source=source, at=at
            )
        )
        await session.commit()
    if source == "seed":
        await _readings(at + datetime.timedelta(seconds=1))


async def test_a_change_the_reading_that_closes_a_window_reads_in_is_in_it(authenticated_client) -> None:
    """A send reads the files again as it starts, at midnight (`client.refresh`): what that reading finds was
    made after the reading before it, on the window's last day, and is the window's - not the next day's."""
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today - 2 * _DAY)
    await _read_in("svetlana", _at(today, datetime.time(0, 0, 4)))

    found = await _on("arbustum", today - 3 * _DAY, today - _DAY)

    assert found.pmc is not None and found.pmc.covered
    assert [uid for _, uid, _, _ in _logged(found.pmc)] == ["svetlana"]
    assert (await _on("arbustum", today)).pmc.changes == (), "nor in the day the reading was made on"  # type: ignore[union-attr]


async def test_a_change_read_in_across_a_window_s_end_cannot_be_placed(authenticated_client) -> None:
    """Read in at 03:15, made after yesterday's 03:15: before the end of yesterday, or after it, is not known.
    The window is not covered, and says between which readings - never that nobody left."""
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today - 2 * _DAY)
    await _read_in("svetlana", _at(today, _DAILY))
    await _readings(_at(today + _DAY, _DAILY))

    found = await _on("arbustum", today - 3 * _DAY, today - _DAY)

    assert found.pmc is not None and not found.pmc.covered
    assert found.pmc.changes == ()
    assert [(u.after, u.at) for u in found.pmc.unplaced] == [(_at(today - _DAY, _DAILY), _at(today, _DAILY))]


async def test_a_change_read_in_across_a_window_s_start_cannot_be_placed(authenticated_client) -> None:
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today)
    await _read_in("svetlana", _at(today - 3 * _DAY, _DAILY))

    found = await _on("arbustum", today - 3 * _DAY, today - _DAY)

    assert found.pmc is not None and not found.pmc.covered
    assert [u.at for u in found.pmc.unplaced] == [_at(today - 3 * _DAY, _DAILY)]


async def test_a_change_the_roster_made_falls_when_it_made_it(authenticated_client) -> None:
    """Through the API or the board's feed, not read from the files: no reading brackets it."""
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today)
    await _read_in("svetlana", _at(today - 3 * _DAY, datetime.time(1)), source="api")

    found = await _on("arbustum", today - 3 * _DAY, today - _DAY)

    assert found.pmc is not None and found.pmc.covered and found.pmc.unplaced == ()
    assert [uid for _, uid, _, _ in _logged(found.pmc)] == ["svetlana"]


async def test_the_record_covers_nothing_before_its_first_reading(authenticated_client) -> None:
    """The log began with #950 and the readings with #1140: between the two, a change read in cannot be placed,
    so the record starts at the later - and says so, rather than that its readings lapsed."""
    await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 20 * _DAY, through=today)
    async with database.session() as session:
        for reading in (await session.execute(sqlmodel.select(RosterReading))).scalars().all():
            if reading.at < _at(today - 10 * _DAY, datetime.time.min):
                await session.delete(reading)
        await session.commit()

    before, after = (
        await _on("arbustum", today - 15 * _DAY, today - _DAY),
        await _on("arbustum", today - 9 * _DAY, today - _DAY),
    )

    assert before.pmc is not None and after.pmc is not None
    assert before.pmc.covered_from == _at(today - 10 * _DAY, _DAILY)
    assert (before.pmc.covered, after.pmc.covered) == (False, True)


async def test_a_change_the_record_dates_is_placed_on_that_day(authenticated_client) -> None:
    """A committer added through the API today, joined on a day the request gives: not one of today's."""
    secretary = await _seeded(authenticated_client)
    today = TODAY
    await _log_kept(today - 10 * _DAY, through=today)
    added = await secretary.post("/api/roster/record/boyau/committers", json={"uid": "jorn", "joined": "2025-06-20"})
    assert added.status_code == 200

    found = await _on("boyau", today)
    dated = await _on("boyau", datetime.date(2025, 6, 20), today)

    assert _logged(found.committers) == []
    assert _logged(dated.committers) == [("committer-joined", "jorn", "2025-06-20", "api")]
