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

"""The reporting line of each office that has none, filled once from the board's adopted decisions:
`app.roster.line_import`, and the admin's routes that preview and run it (`GET /api/roster/reporting-lines`,
`POST /api/roster/import-reporting-lines`), which BAT's admin page asks. See "Whom an office reports to" in
docs/roster.md."""

from __future__ import annotations

import asyncio
import datetime
import itertools
from typing import Any

import pytest

from app import config
from app.actions import board_record_client
from app.roster import feed, line_import, store
from app.roster import service as roster_service
from app.roster.line_import import Outcome
from app.roster.record import BOARD, Body, Kind
from tests.fakes import roles as held_roles

EARLIER = "2025-05-21"
MEETING = "2025-06-18"
LATER = "2025-07-16"
PAGE = "/api/roster/reporting-lines"
IMPORT = "/api/roster/import-reporting-lines"

_ids = itertools.count(1)


def _decision(
    office: str | None,
    line: str | None,
    on: str = MEETING,
    outcome: str | None = "approved",
    *,
    origin: str = "derived",
    changes: list[dict[str, Any]] | None = None,
) -> board_record_client.Decision:
    return board_record_client.Decision(
        id=next(_ids),
        origin=origin,
        agenda_id=on,
        decided_on=datetime.date.fromisoformat(on),
        entity_id=office,
        title=f"Set the line of {office} to {line}",
        outcome=outcome,
        changes=changes,
        reports_to=line,
    )


def _created(office: str, on: str, *, named: bool = True) -> board_record_client.Decision:
    """A decision that creates `office` and sets no line: its action names it where `named`, as one the feed
    carries does, and it is only filed under it where not."""
    entry: dict[str, Any] = {"change_type": "EstablishOffice"}
    if named:
        entry |= {"verb": "establish-office", "payload": {"project": office, "name": office, "holder": "jgenender"}}
    return _decision(office if not named else "somebodyelse", None, on, changes=[entry])


def _newest_first(*decisions: board_record_client.Decision) -> list[board_record_client.Decision]:
    """As `decisions_since` answers them: by meeting, newest first, and the later in a meeting first."""
    return sorted(decisions, key=lambda d: (d.agenda_id, d.id), reverse=True)


def _office(office: str, **fields: Any) -> Body:
    return Body(id=office, kind=Kind.ADDITIONAL_OFFICE, name=office.title(), holder="jgenender", **fields)


def _bodies(*bodies: Body) -> dict[str, Body]:
    board = Body(id=BOARD, kind=Kind.BOARD, name="Board of Directors")
    president = Body(id="president", kind=Kind.EXECUTIVE_OFFICE, name="President", holder="jorn")
    return {body.id: body for body in (board, president, *bodies)}


def _row(imported: line_import.Imported, office: str) -> line_import.Row:
    [row] = [row for row in imported.rows if row.office == office]
    return row


# --- what it does with the record ---------------------------------------------------------------


@pytest.mark.parametrize("newer_first", [True, False])
def test_a_blank_office_takes_the_line_the_newest_adopted_decision_sets(newer_first: bool) -> None:
    """2018-07-18 set Data Privacy under the board, and 2019-12-18 moved it to the President."""
    bodies = _bodies(_office("dataprivacy"))
    older, newer = _decision("dataprivacy", BOARD, EARLIER), _decision("dataprivacy", "president", LATER)

    imported = line_import.fill(bodies, [newer, older] if newer_first else [older, newer])

    assert (bodies["dataprivacy"].reports_to, bodies["dataprivacy"].reports_to_since) == ("president", LATER)
    row = _row(imported, "dataprivacy")
    assert (row.outcome, row.decision) == (Outcome.SET, newer)
    assert [(c.body_id, c.summary) for c in imported.changes] == [
        ("dataprivacy", f"reports to president, from the meeting of {LATER}: Set the line of dataprivacy to president")
    ]


def test_the_later_decision_of_one_meeting_has_the_last_word() -> None:
    bodies = _bodies(_office("tooling"))
    first, second = _decision("tooling", BOARD), _decision("tooling", "president")

    line_import.fill(bodies, _newest_first(first, second))

    assert bodies["tooling"].reports_to == "president"


@pytest.mark.parametrize("outcome", ["tabled", None])
def test_a_decision_not_adopted_sets_no_line(outcome: str | None) -> None:
    """Nor one the minutes do not say was adopted: the store holds no line on such a decision, and a line read
    from it would be one nobody adopted."""
    bodies = _bodies(_office("tooling"))

    imported = line_import.fill(
        bodies, _newest_first(_decision("tooling", BOARD, EARLIER), _decision("tooling", "president", LATER, outcome))
    )

    assert (bodies["tooling"].reports_to, bodies["tooling"].reports_to_since) == (BOARD, EARLIER)
    assert _row(imported, "tooling").outcome is Outcome.SET


@pytest.mark.parametrize("authored_first", [True, False])
def test_the_line_the_secretary_applied_wins_over_the_one_read_back_from_the_minutes(authored_first: bool) -> None:
    """The same decision recorded twice: what BAT held when the Secretary applied the meeting, and the minutes
    read a month later. The applied one is the record."""
    bodies = _bodies(_office("tooling"))
    authored = _decision("tooling", BOARD, origin="authored")
    derived = _decision("tooling", "president")

    line_import.fill(bodies, [authored, derived] if authored_first else [derived, authored])

    assert (bodies["tooling"].reports_to, bodies["tooling"].reports_to_since) == (BOARD, MEETING)


def test_a_line_read_back_from_another_meeting_still_counts() -> None:
    """Only the same meeting's derived decision gives way: a later meeting's line is a later line."""
    bodies = _bodies(_office("tooling"))

    line_import.fill(
        bodies,
        _newest_first(_decision("tooling", BOARD, EARLIER, origin="authored"), _decision("tooling", "president")),
    )

    assert (bodies["tooling"].reports_to, bodies["tooling"].reports_to_since) == ("president", MEETING)


@pytest.mark.parametrize("named", [True, False])
def test_a_line_older_than_the_decision_that_created_the_office_again_is_not_its_own(named: bool) -> None:
    """An office ended and created again, which the record holds with no day it began: the line was its
    predecessor's."""
    bodies = _bodies(_office("tooling"))

    imported = line_import.fill(
        bodies, _newest_first(_decision("tooling", BOARD, EARLIER), _created("tooling", LATER, named=named))
    )

    assert bodies["tooling"].reports_to is None
    row = _row(imported, "tooling")
    assert (row.outcome, row.detail) == (
        Outcome.NOT_KEPT,
        f"not kept: the line to board set on {EARLIER} is older than the decision of {LATER} that created or ended"
        " tooling",
    )


def test_the_decision_that_creates_an_office_may_set_its_line() -> None:
    bodies = _bodies(_office("tooling"))
    created = _created("tooling", MEETING)
    created = created.model_copy(update={"entity_id": "tooling", "reports_to": BOARD})

    line_import.fill(bodies, [created])

    assert (bodies["tooling"].reports_to, bodies["tooling"].reports_to_since) == (BOARD, MEETING)


def test_where_the_newest_line_is_not_kept_the_office_stays_blank() -> None:
    """The older line is one the board replaced: never taken in its place."""
    bodies = _bodies(_office("tooling"))

    imported = line_import.fill(
        bodies, _newest_first(_decision("tooling", BOARD, EARLIER), _decision("tooling", "nonesuch", LATER))
    )

    assert bodies["tooling"].reports_to is None
    assert _row(imported, "tooling").outcome is Outcome.NOT_KEPT


def test_a_line_an_office_has_is_never_overwritten() -> None:
    bodies = _bodies(_office("tooling", reports_to=BOARD, reports_to_since=EARLIER))

    imported = line_import.fill(bodies, [_decision("tooling", "president", LATER)])

    assert (bodies["tooling"].reports_to, bodies["tooling"].reports_to_since) == (BOARD, EARLIER)
    assert imported.changes == []
    row = _row(imported, "tooling")
    assert (row.outcome, row.detail) == (
        Outcome.HAS_A_LINE,
        f"has its line already, to board since {EARLIER}: left as it is",
    )


def test_an_ended_office_is_not_filled() -> None:
    bodies = _bodies(_office("tooling", retired=LATER))

    imported = line_import.fill(bodies, [_decision("tooling", "president")])

    assert bodies["tooling"].reports_to is None
    assert imported.changes == []
    assert (_row(imported, "tooling").outcome, _row(imported, "tooling").detail) == (
        Outcome.ENDED,
        f"ended on {LATER}: not filled",
    )


@pytest.mark.parametrize(
    ("bodies", "why"),
    [
        (_bodies(_office("assistantsecurity")), "the roster has no office security"),
        (_bodies(_office("assistantsecurity"), _office("security", retired=EARLIER)), "security has ended"),
        (
            _bodies(_office("assistantsecurity", established=LATER), _office("security")),
            f"assistantsecurity was created on {LATER}, after it",
        ),
    ],
)
def test_a_line_the_record_cannot_keep_is_not_kept_and_said(bodies: dict[str, Body], why: str) -> None:
    imported = line_import.fill(bodies, [_decision("assistantsecurity", "security")])

    assert bodies["assistantsecurity"].reports_to is None
    assert imported.changes == []
    row = _row(imported, "assistantsecurity")
    assert (row.outcome, row.detail) == (
        Outcome.NOT_KEPT,
        f"not kept: the line of assistantsecurity to security set on {MEETING}: {why}",
    )


def test_a_line_that_closes_a_loop_is_not_kept_and_the_older_one_is() -> None:
    """The older line is on the office whose id sorts last, so the order is the meetings' and not the ids'."""
    bodies = _bodies(_office("alpha"), _office("zeta"))

    imported = line_import.fill(
        bodies, _newest_first(_decision("zeta", "alpha", EARLIER), _decision("alpha", "zeta", LATER))
    )

    assert (bodies["zeta"].reports_to, bodies["alpha"].reports_to) == ("alpha", None)
    assert _row(imported, "alpha").outcome is Outcome.NOT_KEPT


def test_an_office_with_no_decision_and_a_decision_with_no_office_are_both_said() -> None:
    bodies = _bodies(_office("tooling"))

    imported = line_import.fill(bodies, [_decision("nonesuch", "president")])

    assert [(row.office, row.outcome) for row in imported.rows] == [
        ("president", Outcome.NO_DECISION),
        ("tooling", Outcome.NO_DECISION),
        ("nonesuch", Outcome.NO_OFFICE),
    ]
    assert _row(imported, "nonesuch").detail == "the roster holds no office nonesuch"


def test_a_second_fill_changes_nothing() -> None:
    bodies = _bodies(_office("tooling"), _office("legal"))
    decisions = [_decision("tooling", "president"), _decision("legal", BOARD)]
    line_import.fill(bodies, decisions)
    filled = {office: body.model_copy(deep=True) for office, body in bodies.items()}

    again = line_import.fill(bodies, decisions)

    assert again.changes == []
    assert bodies == filled
    assert {row.outcome for row in again.rows if row.office in ("tooling", "legal")} == {Outcome.HAS_A_LINE}


# --- the routes ---------------------------------------------------------------------------------


@pytest.fixture
async def seeded(running_app, board_records_fake, monkeypatch) -> Any:
    """The roster seeded from the fixture's committee-info, inside the running app, the lock free; and the board
    records feed answering, with no decision recorded until a test records one (`_store`)."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        yield board_records_fake


def _store(feed_of: Any, origin: str, office: str, line: str | None, on: str = MEETING) -> None:
    """An adopted decision filed under `office` that sets `line`, as the feed records it."""
    feed_of.decide(
        agenda_id=on,
        title=f"Set the line of {office}",
        origin=origin,
        entity_id=office,
        outcome="approved",
        reports_to=line,
    )


def _row_of(answer: dict[str, Any], office: str) -> dict[str, Any]:
    [row] = [row for row in answer["rows"] if row["office"] == office]
    return row


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_without_a_session_neither_is_answered(seeded, running_app, method: str) -> None:
    _store(seeded, "derived", "w3crelations", "president")
    url = PAGE if method == "GET" else IMPORT

    response = await running_app.test_client().open(url, method=method)

    assert response.status_code == 403
    assert (await store.load()).bodies["w3crelations"].reports_to is None


@pytest.mark.parametrize("roles", ["", "secretary"])
@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_nobody_but_an_admin_may_see_or_run_it(
    seeded, authenticated_client, monkeypatch, roles: str, method: str
) -> None:
    held_roles.holding(monkeypatch, known=["dle"])
    _store(seeded, "derived", "w3crelations", "president")
    client = await authenticated_client("dle", roles=roles)

    response = await client.open(PAGE if method == "GET" else IMPORT, method=method)

    assert response.status_code == 403
    assert "w3crelations" not in await response.get_data(as_text=True)
    assert (await store.load()).bodies["w3crelations"].reports_to is None


async def test_the_preview_says_what_the_import_would_do_and_does_nothing(seeded, authenticated_client) -> None:
    _store(seeded, "derived", "w3crelations", "president")
    client = await authenticated_client("halldor", roles="admin")

    response = await client.get(PAGE)

    assert response.status_code == 200, await response.get_data(as_text=True)
    answer = await response.get_json()
    row = _row_of(answer, "w3crelations")
    assert (row["outcome"], row["decision"]) == (
        "set",
        {"agenda_id": MEETING, "title": "Set the line of w3crelations", "reports_to": "president"},
    )
    assert (answer["seeded"], answer["lines_set"]) == (True, 1)
    assert (await store.load()).bodies["w3crelations"].reports_to is None
    assert [e for e in await roster_service.get_roster_events("w3crelations") if e.source == "import"] == []


async def test_an_admin_imports_the_line_an_authored_decision_reads_back_from_the_minutes(
    seeded, running_app, authenticated_client, monkeypatch
) -> None:
    """2026-07-22's 3A was applied before lines were read: its authored row has none, and the derived row of
    the same decision has it. The feed answers the authored row with the line read back from the derived one
    (`lines_read_back` in BAT), and the authored row is the record. The import schedules nothing: what it did is
    saved when it answers, and nothing of it is on the roster's own feed."""
    _store(seeded, "authored", "w3crelations", BOARD)
    _store(seeded, "derived", "w3crelations", BOARD)
    logged = len(await roster_service.get_roster_changes())
    client = await authenticated_client("halldor", roles="admin")
    scheduled: list[object] = []
    monkeypatch.setattr(running_app, "add_background_task", lambda task, *_args, **_kwargs: scheduled.append(task))

    response = await client.post(IMPORT)

    assert response.status_code == 200, await response.get_data(as_text=True)
    answer = await response.get_json()
    assert answer["lines_set"] == 1
    assert _row_of(answer, "w3crelations")["outcome"] == "set"
    assert scheduled == []
    w3crelations = (await store.load()).bodies["w3crelations"]
    assert (w3crelations.reports_to, w3crelations.reports_to_since) == (BOARD, MEETING)
    [event] = [e for e in await roster_service.get_roster_events("w3crelations") if e.source == "import"]
    assert (event.source, event.by, event.summary) == (
        "import",
        "halldor",
        f"reports to board, from the meeting of {MEETING}: Set the line of w3crelations",
    )
    assert len(await roster_service.get_roster_changes()) == logged, "the directory reads this log"


async def test_the_import_waits_for_the_roster_s_lock(seeded) -> None:
    """Held by every other writer of the roster: one that saved under it would be written over."""
    _store(seeded, "derived", "w3crelations", "president")

    async with store.LOCK:
        running = asyncio.create_task(line_import.run("halldor"))
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(running), 2)
        assert (await store.load()).bodies["w3crelations"].reports_to is None

    assert (await running).lines_set == 1
    assert (await store.load()).bodies["w3crelations"].reports_to == "president"


async def test_the_import_seeds_a_roster_never_read(running_app, board_records_fake, monkeypatch) -> None:
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    async with running_app.app_context():
        assert not await store.is_seeded(), "the precondition"

        await line_import.run("halldor")

        assert await store.is_seeded()


async def test_a_second_run_changes_nothing(seeded, authenticated_client) -> None:
    _store(seeded, "derived", "w3crelations", "president")
    client = await authenticated_client("halldor", roles="admin")
    assert (await client.post(IMPORT)).status_code == 200
    first = await store.load()

    response = await client.post(IMPORT)

    answer = await response.get_json()
    assert answer["lines_set"] == 0
    assert _row_of(answer, "w3crelations")["outcome"] == "has a line"
    assert (await store.load()).bodies == first.bodies
    assert len([e for e in await roster_service.get_roster_events("w3crelations") if e.source == "import"]) == 1
