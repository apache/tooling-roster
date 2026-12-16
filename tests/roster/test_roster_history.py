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

"""History from older sources (apache/tooling-migration#37): kept apart from the change log, so that it is
answered and never carried into LDAP or announced, and covering a role where the log does not."""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from app import config
from app.roster import changes, notices, store
from app.roster import service as roster_service
from app.roster.tables import RosterChange, RosterHistory, RosterHistoryCoverage
from tests.roster.membership import (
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

COMMITTEE_INFO = "backfill:committee-info"
REPORTER = "backfill:reporter"
BEGAN = TODAY - 20 * _DAY
"""The day the change log begins, at noon (`_log_kept`)."""


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published, for the first read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


def _coverage(
    start: datetime.datetime,
    end: datetime.datetime,
    *,
    role: str = "pmc",
    source: str = COMMITTEE_INFO,
    body_id: str = "arbustum",
    gaps: list[tuple[datetime.datetime, datetime.datetime]] | None = None,
) -> RosterHistoryCoverage:
    return RosterHistoryCoverage(
        body_id=body_id,
        role=role,
        source=source,
        covered_from=start,
        covered_until=end,
        gaps=[{"from": a.isoformat(), "until": b.isoformat()} for a, b in gaps or []],
    )


def _row(uid: str, change: str = "left", **fields: Any) -> RosterHistory:
    defaults: dict[str, Any] = {"body_id": "arbustum", "role": "pmc", "source": COMMITTEE_INFO}
    return RosterHistory(uid=uid, change=change, **(defaults | fields))


async def _backfilled(coverage: RosterHistoryCoverage, *rows: RosterHistory) -> None:
    await roster_service.replace_history([(coverage, list(rows))])


# --- never carried out ----------------------------------------------------------------------------


async def _the_log() -> list[int]:
    """The change log, by id, as the directory reads it (`GET /api/roster/changes`)."""
    return [change.id or 0 for change in await roster_service.get_roster_changes()]


async def test_a_backfilled_row_reaches_neither_the_change_log_nor_the_notices(
    authenticated_client, monkeypatch
) -> None:
    """The directory reads the change log, which history never enters, and the notices are sent from it: nothing is
    carried into LDAP or mailed. A change the roster logs reaches the notices first, so the test would see one that
    reached them."""
    sent: list[Any] = []

    async def send(change: Any, bodies: Any) -> None:
        sent.append(change)

    monkeypatch.setattr(notices, "_sent", send)
    await _seeded(authenticated_client)
    logged = RosterChange(body_id="arbustum", body_kind="pmc", body_name="Arbustum", change="committer-joined", uid="x")
    await roster_service.save_roster([], [], changes=[logged])
    await notices.catch_up()
    assert [c.uid for c in sent] == ["x"], "a logged change reaches the notices"
    sent.clear()
    logged_before = await _the_log()
    await roster_service.replace_history(
        [
            (
                _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN)),
                [_row("old-member", on=(BEGAN - 50 * _DAY).isoformat(), by=_at(BEGAN - 49 * _DAY))],
            ),
            (
                _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), role="committers", source=REPORTER),
                [_row("committer", "committer-joined", role="committers", source=REPORTER, by=_at(BEGAN - 40 * _DAY))],
            ),
        ]
    )

    await notices.catch_up()

    assert await _the_log() == logged_before, "the change log has nothing new"
    assert sent == [], "the notices sent nothing"
    answered = await _on("arbustum", BEGAN - 60 * _DAY, BEGAN - 30 * _DAY)
    assert answered.pmc is not None
    assert _logged(answered.pmc) == [("left", "old-member", (BEGAN - 50 * _DAY).isoformat(), COMMITTEE_INFO)]
    assert answered.pmc.unplaced == (), "the committers' history is not the PMC's"


# --- what is answered -----------------------------------------------------------------------------


async def test_a_backfilled_change_is_answered_with_its_source_and_evidence(authenticated_client) -> None:
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN)),
        _row("dated", on=(BEGAN - 50 * _DAY).isoformat(), by=_at(BEGAN - 45 * _DAY), evidence="r100:r101"),
        _row("between", after=_at(BEGAN - 30 * _DAY), by=_at(BEGAN - 29 * _DAY), evidence="r200:r201"),
    )

    found = await _on("arbustum", BEGAN - 60 * _DAY, BEGAN - 25 * _DAY)

    assert found.pmc is not None and found.pmc.covered
    assert [(c.uid, c.on, c.at, c.after, c.source, c.evidence) for c in found.pmc.changes] == [
        ("dated", (BEGAN - 50 * _DAY).isoformat(), _at(BEGAN - 45 * _DAY), None, COMMITTEE_INFO, "r100:r101"),
        ("between", None, _at(BEGAN - 29 * _DAY), _at(BEGAN - 30 * _DAY), COMMITTEE_INFO, "r200:r201"),
    ]


async def test_an_undated_change_across_a_window_s_edge_cannot_be_placed(authenticated_client) -> None:
    """Made somewhere between two readings, and the window's start lies between them: it may be on either
    side, so the window is not covered, and the change is said to be unplaced rather than left out."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN)),
        _row("across", after=_at(BEGAN - 52 * _DAY), by=_at(BEGAN - 48 * _DAY)),
    )

    across = await _on("arbustum", BEGAN - 50 * _DAY, BEGAN - 40 * _DAY)
    within = await _on("arbustum", BEGAN - 55 * _DAY, BEGAN - 40 * _DAY)

    assert across.pmc is not None and not across.pmc.covered
    assert across.pmc.changes == ()
    assert [(u.after, u.at) for u in across.pmc.unplaced] == [(_at(BEGAN - 52 * _DAY), _at(BEGAN - 48 * _DAY))]
    assert within.pmc is not None and within.pmc.covered
    assert [c.uid for c in within.pmc.changes] == ["across"]


async def _boyau_backfilled_then_renamed(authenticated_client: Any) -> None:
    """Boyau's history backfilled under its id, then Boyau renamed Causeway."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), body_id="boyau"),
        _row("old-member", body_id="boyau", on=(BEGAN - 50 * _DAY).isoformat(), by=_at(BEGAN - 49 * _DAY)),
    )
    async with store.LOCK:
        roster = await store.load()
        changes.rename(roster.bodies, previous="boyau", project="causeway", name="Causeway", on=MEETING)
        await _saved(roster, "causeway", "renamed from Boyau", removed=["boyau"])


async def test_a_body_s_history_moves_with_it_when_it_is_renamed(authenticated_client) -> None:
    await _boyau_backfilled_then_renamed(authenticated_client)

    found = await _on("causeway", BEGAN - 60 * _DAY, BEGAN - 40 * _DAY)

    assert found.pmc is not None and found.pmc.covered
    assert [c.uid for c in found.pmc.changes] == ["old-member"]
    assert await roster_service.get_history("boyau") == ([], []), "nothing is left under the id it left"


async def test_a_rename_clears_what_was_backfilled_under_the_id_it_takes(authenticated_client) -> None:
    """History left under an id no body holds - a backfill of a body the record has not got - is not the history of
    the body renamed to that id."""
    await _seeded(authenticated_client)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), body_id="causeway"),
        _row("orphan", body_id="causeway", on=(BEGAN - 50 * _DAY).isoformat(), by=_at(BEGAN - 49 * _DAY)),
    )

    await _boyau_backfilled_then_renamed(authenticated_client)

    rows, _coverage_rows = await roster_service.get_history("causeway")
    assert [row.uid for row in rows] == ["old-member"]


async def test_a_body_that_takes_an_id_another_had_takes_none_of_its_history(authenticated_client) -> None:
    """What was backfilled under an id is the body's that had it, wherever it went: not the one that takes the id
    after it - which the log keeps apart the same way (test_roster_membership_log)."""
    await _boyau_backfilled_then_renamed(authenticated_client)
    async with store.LOCK:
        roster = await store.load()
        establishment = changes.Establishment(project="boyau", name="Boyau", chair="stranger", members=["stranger"])
        assert changes.establish(roster.bodies, establishment, MEETING)
        await _saved(roster, "boyau", "a different body, established anew")

    anew = await _on("boyau", BEGAN - 60 * _DAY, BEGAN - 40 * _DAY)

    assert anew.pmc is not None
    assert anew.pmc.changes == ()
    assert not anew.pmc.covered
    assert anew.pmc.coverage[0].source == "observed", "only the log, which began later"


async def test_a_source_reaching_into_the_log_s_own_stretch_says_nothing_twice(authenticated_client) -> None:
    """committee-info.txt's history runs up to today; from where the log begins, the log is the record."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    logged = RosterChange(
        body_id="arbustum", body_kind="pmc", body_name="Arbustum", change="joined", uid="dup", source="feed",
        at=_at(BEGAN + 5 * _DAY),
    )  # fmt: skip
    await roster_service.save_roster([], [], changes=[logged])
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(TODAY)),
        _row("dup", "joined", after=_at(BEGAN + 4 * _DAY), by=_at(BEGAN + 6 * _DAY)),
    )

    found = await _on("arbustum", BEGAN + _DAY, BEGAN + 10 * _DAY)

    assert found.pmc is not None and found.pmc.covered
    assert _logged(found.pmc) == [("joined", "dup", None, "feed")]
    assert found.pmc.unplaced == ()
    assert found.pmc.coverage[0].covered_until == _at(BEGAN), "the source cut where the log begins"


async def test_a_change_dated_before_the_log_began_and_read_after_it_is_the_older_source_s(
    authenticated_client,
) -> None:
    """committee-info is often edited late: a join dated three days before the log began, read in two days after.
    The log read for a window before it began holds no copy of it, so the older source answers it - once."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    logged = RosterChange(
        body_id="arbustum", body_kind="pmc", body_name="Arbustum", change="joined", uid="late", source="seed",
        at=_at(BEGAN + 2 * _DAY),
    )  # fmt: skip
    await roster_service.save_roster([], [], changes=[logged])
    day = (BEGAN - 3 * _DAY).isoformat()
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(TODAY)),
        _row("late", "joined", on=day, by=_at(BEGAN + 2 * _DAY)),
    )

    before = await _on("arbustum", BEGAN - 5 * _DAY, BEGAN - _DAY)
    across = await _on("arbustum", BEGAN - 5 * _DAY, BEGAN + 5 * _DAY)

    assert before.pmc is not None and before.pmc.covered
    assert [(c.uid, c.source) for c in before.pmc.changes] == [("late", COMMITTEE_INFO)]
    assert across.pmc is not None
    assert [c.uid for c in across.pmc.changes].count("late") == 1, "said once, where the log has it too"


async def test_a_committers_row_is_no_part_of_the_pmc_s_answer(authenticated_client) -> None:
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), role="committers", source=REPORTER),
        _row("newbie", "committer-joined", role="committers", source=REPORTER, on=(BEGAN - 50 * _DAY).isoformat(),
             by=_at(BEGAN - 50 * _DAY)),
    )  # fmt: skip

    found = await _on("arbustum", BEGAN - 60 * _DAY, BEGAN - 40 * _DAY)

    assert found.pmc is not None
    assert (found.pmc.changes, found.pmc.unplaced) == ((), ())


# --- coverage --------------------------------------------------------------------------------------


async def test_a_backfill_that_reaches_the_log_covers_a_window_before_it(authenticated_client) -> None:
    """The two back to back are one record: it starts where the backfill does, and a window across the moment
    one hands over to the other is covered."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(_coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN)))

    before, across = [
        await _on("arbustum", since, until)
        for since, until in (
            (BEGAN - 60 * _DAY, BEGAN - 50 * _DAY),
            (BEGAN - 5 * _DAY, BEGAN + 5 * _DAY),
        )
    ]

    assert before.pmc is not None and across.pmc is not None
    assert (before.pmc.covered, across.pmc.covered) == (True, True)
    assert across.pmc.covered_from == _at(BEGAN - 100 * _DAY)
    assert [(c.source, c.covered_from) for c in across.pmc.coverage] == [
        (COMMITTEE_INFO, _at(BEGAN - 100 * _DAY)),
        ("observed", _at(BEGAN)),
    ]


async def test_a_backfill_that_stops_short_of_the_log_leaves_the_moment_between_uncovered(
    authenticated_client,
) -> None:
    """The record starts where the log does, as without a backfill: what lies before it is not one run."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(_coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN - _DAY)))

    inside, across = [
        await _on("arbustum", since, until)
        for since, until in (
            (BEGAN - 60 * _DAY, BEGAN - 50 * _DAY),
            (BEGAN - 5 * _DAY, BEGAN + 5 * _DAY),
        )
    ]

    assert inside.pmc is not None and across.pmc is not None
    assert (inside.pmc.covered, across.pmc.covered) == (True, False)
    assert across.pmc.covered_from == _at(BEGAN), "where the log begins"


async def test_a_window_a_backfill_could_not_read_is_not_covered(authenticated_client) -> None:
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    gap = (_at(BEGAN - 50 * _DAY), _at(BEGAN - 45 * _DAY))
    await _backfilled(_coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), gaps=[gap]))

    across, outside = [
        await _on("arbustum", since, until)
        for since, until in (
            (BEGAN - 55 * _DAY, BEGAN - 40 * _DAY),
            (BEGAN - 44 * _DAY, BEGAN - 30 * _DAY),
        )
    ]

    assert across.pmc is not None and outside.pmc is not None
    assert (across.pmc.covered, outside.pmc.covered) == (False, True)
    assert across.pmc.covered_from == _at(BEGAN - 100 * _DAY), "a gap does not break the run"
    assert [(g.from_, g.until) for g in across.pmc.coverage[0].gaps] == [gap]


async def test_a_gap_given_with_an_offset_is_kept_in_utc(authenticated_client) -> None:
    """The digest names a gap by its day: one from 23:00 at +02:00 began the day before, in UTC."""
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    plus_two = datetime.timezone(datetime.timedelta(hours=2))
    begins = datetime.datetime(2025, 1, 10, 1, 0, tzinfo=plus_two)
    await _backfilled(_coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), gaps=[(begins, begins + 5 * _DAY)]))

    _rows, (coverage,) = await roster_service.get_history("arbustum")

    assert coverage.gaps[0]["from"] == "2025-01-09T23:00:00+00:00"


async def test_a_backfill_of_committers_covers_them_where_the_log_covers_none(authenticated_client) -> None:
    await _seeded(authenticated_client)
    await _log_kept(BEGAN, through=TODAY)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), role="committers", source=REPORTER),
        _row(
            "newbie",
            "committer-joined",
            role="committers",
            source=REPORTER,
            on=(BEGAN - 50 * _DAY).isoformat(),
            by=_at(BEGAN - 50 * _DAY),
        ),
    )

    within, after = [
        await _on("arbustum", since, until)
        for since, until in (
            (BEGAN - 60 * _DAY, BEGAN - 40 * _DAY),
            (BEGAN + _DAY, BEGAN + 5 * _DAY),
        )
    ]

    assert within.committers is not None and after.committers is not None
    assert within.committers.covered
    assert _logged(within.committers) == [("committer-joined", "newbie", (BEGAN - 50 * _DAY).isoformat(), REPORTER)]
    assert not after.committers.covered, "after the backfill, as before it, no source covers committers"
    assert within.pmc is not None and within.pmc.covered_from == _at(BEGAN), "the PMC's record is its own"


# --- writing it ------------------------------------------------------------------------------------


async def test_a_backfill_run_again_replaces_what_it_wrote_and_nothing_else(authenticated_client) -> None:
    """Its own body, role and source - each of the three: another source of the same role, and the same source
    of another role, are kept."""
    await _seeded(authenticated_client)
    await _backfilled(
        _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), source=REPORTER),
        _row("same-role", by=_at(BEGAN), source=REPORTER),
    )
    committers = _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN), role="committers")
    await _backfilled(committers, _row("same-source", "committer-joined", role="committers", by=_at(BEGAN)))
    await _backfilled(_coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN)), _row("first", by=_at(BEGAN)))

    await _backfilled(_coverage(_at(BEGAN - 90 * _DAY), _at(BEGAN)), _row("second", by=_at(BEGAN)))

    rows, coverage = await roster_service.get_history("arbustum")
    assert sorted(row.uid for row in rows) == ["same-role", "same-source", "second"]
    assert sorted((c.role, c.source, c.covered_from) for c in coverage) == [
        ("committers", COMMITTEE_INFO, _at(BEGAN - 100 * _DAY)),
        ("pmc", COMMITTEE_INFO, _at(BEGAN - 90 * _DAY)),
        ("pmc", REPORTER, _at(BEGAN - 100 * _DAY)),
    ]


async def test_a_row_of_another_body_role_or_source_than_its_coverage_is_refused(authenticated_client) -> None:
    await _seeded(authenticated_client)
    coverage = _coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN))

    for stray in (
        _row("x", body_id="boyau", by=_at(BEGAN)),
        _row("x", role="committers", by=_at(BEGAN)),
        _row("x", source=REPORTER, by=_at(BEGAN)),
    ):
        with pytest.raises(ValueError, match="history of"):
            await _backfilled(coverage, stray)

    assert await roster_service.get_history("arbustum") == ([], [])
    assert await roster_service.get_history("boyau") == ([], [])


_NAIVE = datetime.datetime(2025, 1, 1)


@pytest.mark.parametrize(
    ("coverage", "row"),
    [
        pytest.param({"role": "office"}, {}, id="a role it keeps no history of"),
        pytest.param({}, {"change": "committer-joined"}, id="a change of another role"),
        pytest.param({"covered_from": _at(BEGAN), "covered_until": _at(BEGAN - _DAY)}, {}, id="ends before it begins"),
        pytest.param({"covered_from": _NAIVE}, {}, id="a start with no timezone"),
        pytest.param({"gaps": [(_NAIVE, _NAIVE + _DAY)]}, {}, id="a gap with no timezone"),
        pytest.param({"gaps": [(_at(BEGAN - _DAY), _at(BEGAN - 2 * _DAY))]}, {}, id="a gap that ends before it begins"),
        pytest.param({}, {"by": _NAIVE}, id="a by with no timezone"),
        pytest.param({}, {"on": "before-tracking"}, id="a day that is not one"),
    ],
)
async def test_a_history_that_could_not_be_read_back_is_refused_and_nothing_is_written(
    authenticated_client, coverage: dict[str, Any], row: dict[str, Any]
) -> None:
    """Written, any of these would make every later read of the body fail, or answer nonsense."""
    await _seeded(authenticated_client)
    gaps = coverage.pop("gaps", None)
    fields = {"covered_from": _at(BEGAN - 100 * _DAY), "covered_until": _at(BEGAN)} | coverage
    bad = _coverage(fields.pop("covered_from"), fields.pop("covered_until"), gaps=gaps, **fields)
    stray = _row("x", **({"by": _at(BEGAN)} | row | {"role": bad.role}))

    with pytest.raises(ValueError, match="history of"):
        await _backfilled(bad, stray)

    assert await roster_service.get_history("arbustum") == ([], [])


async def test_a_refused_body_takes_back_the_ones_before_it_in_the_same_call(authenticated_client) -> None:
    """One transaction: a backfill that fails part way changes nothing, and can be run again."""
    await _seeded(authenticated_client)
    await _backfilled(_coverage(_at(BEGAN - 100 * _DAY), _at(BEGAN)), _row("kept", by=_at(BEGAN)))

    with pytest.raises(ValueError, match="history of"):
        await roster_service.replace_history(
            [
                (_coverage(_at(BEGAN - 90 * _DAY), _at(BEGAN)), [_row("replacing", by=_at(BEGAN))]),
                (_coverage(_at(BEGAN - 90 * _DAY), _at(BEGAN), body_id="boyau"), [_row("stray", by=_at(BEGAN))]),
            ]
        )

    rows, coverage = await roster_service.get_history("arbustum")
    assert [row.uid for row in rows] == ["kept"]
    assert [c.covered_from for c in coverage] == [_at(BEGAN - 100 * _DAY)]
