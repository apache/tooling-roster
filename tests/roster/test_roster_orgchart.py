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

"""The roster's public org chart (`app.roster.orgchart`, `GET /api/roster/orgchart`): one entry for the board
and each current office, board committee and President's committee, and where each one's line comes from.
See "The org chart" in docs/roster.md."""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from app import config
from app.actions import board_record_client
from app.roster import database, feed, orgchart, store
from app.roster.record import BOARD, VACANT, Body, Kind
from app.roster.tables import RosterBody

MEETING = "2025-05-21"
LATER = "2025-06-18"

STEWARDSHIP = "recordsstewardship"
ASSISTANT = "assistantvicepresidentw3crelations"


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published, for the read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


@pytest.fixture
async def seeded(running_app) -> Any:
    """The roster seeded from the fixture's committee-info, inside the running app."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        yield


def _established(office: str, name: str, line: str, holder: str) -> dict[str, Any]:
    return {
        "title": f"Establish the Office of {name}",
        "entity": office,
        "reports_to": line,
        "actions": [{"verb": "establish-office", "project": office, "name": name, "holder": holder}],
    }


def _moved(office: str, line: str) -> dict[str, Any]:
    return {"title": f"Set the line of {office}", "entity": office, "reports_to": line}


def _ended(office: str) -> dict[str, Any]:
    return {"title": f"Terminate the Office of {office}", "actions": [{"verb": "terminate-office", "project": office}]}


FIXTURE_MEETING: tuple[dict[str, Any], ...] = (
    _established(STEWARDSHIP, "Vice President, Records Stewardship", BOARD, "thomasfisher"),
    _established(ASSISTANT, "Assistant Vice President, W3C Relations", "w3crelations", "raymond46"),
)
"""The fixture's 2025-05-21 7D and 7E as the board records feed carries them, adopted: one office at the
direction of the Board of Directors, and an assistant at the direction of and reporting to the Vice President,
W3C Relations (tests/actions/test_board_decisions.py reads them off the agenda)."""


async def _applied(*decisions: dict[str, Any], meeting: str = MEETING) -> None:
    document = {"meeting": meeting, "sequence": 1, "decisions": list(decisions), "appointments": []}
    published = datetime.datetime.fromisoformat(f"{meeting}T12:00:00+00:00")
    await feed._apply(board_record_client.Publication(agenda_id=meeting, sequence=1, published_at=published), document)


async def _chart(running_app) -> dict[str, dict[str, Any]]:
    """The chart as somebody with no session reads it, by id."""
    response = await running_app.test_client().get("/api/roster/orgchart")
    assert response.status_code == 200, await response.get_data(as_text=True)
    return {entry["id"]: entry for entry in await response.get_json()}


def _line(entry: dict[str, Any]) -> tuple[str | None, str]:
    return entry["reports_to"], entry["basis"]


# --- who may read it --------------------------------------------------------------------------------


async def test_anybody_reads_the_chart_without_a_session_and_may_keep_it_a_few_minutes(seeded, running_app) -> None:
    response = await running_app.test_client().get("/api/roster/orgchart")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=300"
    entries = await response.get_json()
    assert {key for entry in entries for key in entry} == {"id", "name", "kind", "holder", "reports_to", "basis"}
    assert entries[0] == {
        "id": BOARD,
        "name": "Board of Directors",
        "kind": "board",
        "holder": None,
        "reports_to": None,
        "basis": "root",
    }


# --- the line, and where it comes from --------------------------------------------------------------


async def test_a_line_a_resolution_set_is_the_record_s(seeded, running_app) -> None:
    await _applied(*FIXTURE_MEETING)

    chart = await _chart(running_app)

    assert _line(chart[STEWARDSHIP]) == (BOARD, "resolution")
    assert _line(chart[ASSISTANT]) == ("w3crelations", "resolution")
    assert chart[ASSISTANT]["holder"] == "raymond46"


async def test_a_line_a_resolution_set_wins_over_the_line_by_kind(seeded, running_app) -> None:
    await _applied(_moved("treasurer", "president"))

    chart = await _chart(running_app)

    assert _line(chart["treasurer"]) == ("president", "resolution")
    assert _line(chart["secretary"]) == (BOARD, "kind"), "an executive office with no line set"


@pytest.mark.parametrize(
    ("body", "kind", "line"),
    [
        ("president", "executive-office", (BOARD, "kind")),
        ("treasurer", "executive-office", (BOARD, "kind")),
        ("executive-vice-president", "executive-office", (BOARD, "kind")),
        ("legal", "board-committee", (BOARD, "kind")),
        ("brand", "presidents-committee", ("president", "kind")),
        ("assistant-treasurer", "executive-office", ("treasurer", "default")),
        ("assistant-secretary", "executive-office", ("secretary", "default")),
        ("w3crelations", "additional-office", (BOARD, "default")),
        ("assistant-legal", "additional-office", ("legal", "default")),
    ],
    ids=[
        "president",
        "treasurer",
        "executive-vice-president",
        "legal",
        "brand",
        "assistant-treasurer",
        "assistant-secretary",
        "w3crelations",
        "assistant-legal",
    ],
)
async def test_with_no_line_on_record_a_body_has_one_by_kind_or_by_default(
    seeded, running_app, body, kind, line
) -> None:
    """By default an assistant reports to the body it is the assistant of, and every other office to the board."""
    chart = await _chart(running_app)

    assert chart[body]["kind"] == kind, "the fixture's kind, which this is about"
    assert _line(chart[body]) == line


async def test_the_board_is_the_root_and_nothing_else_is(seeded, running_app) -> None:
    chart = await _chart(running_app)

    assert [entry["id"] for entry in chart.values() if entry["basis"] == "root"] == [BOARD]
    assert all(entry["reports_to"] is not None for entry in chart.values() if entry["basis"] in ("kind", "resolution"))


# --- what it holds ----------------------------------------------------------------------------------


async def test_the_chart_has_offices_and_the_board_s_and_president_s_committees_and_no_pmc(seeded, running_app) -> None:
    chart = await _chart(running_app)
    async with running_app.app_context():
        record = {body.id: body for body in (await store.load()).bodies.values() if body.current}

    assert "arbustum" in record, "the fixture's record has a PMC"
    assert {entry["kind"] for entry in chart.values()} == {
        "board",
        "board-committee",
        "presidents-committee",
        "executive-office",
        "additional-office",
    }
    assert set(chart) == {BOARD} | {body.id for body in record.values() if body.kind != Kind.PMC}
    assert chart["legal"]["holder"] == "nozer", "a committee's chair"
    assert chart["president"]["holder"] == "jorn", "an office's holder"


async def test_an_ended_office_is_no_entry_and_a_line_to_it_is_given_as_stored(seeded, running_app) -> None:
    """The record keeps the lines that name an office that has ended: the page shows them as not on record."""
    await _applied(
        _established("eoff", "Vice President, E", BOARD, "thomasfisher"), _moved("jakartaeerelations", "eoff")
    )
    assert _line((await _chart(running_app))["jakartaeerelations"]) == ("eoff", "resolution")

    await _applied(_ended("eoff"), meeting=LATER)
    chart = await _chart(running_app)

    assert "eoff" not in chart
    assert _line(chart["jakartaeerelations"]) == ("eoff", "resolution")


def _office(body_id: str, **fields: Any) -> Body:
    return Body(id=body_id, kind=Kind.EXECUTIVE_OFFICE, name=body_id.title(), **fields)


def test_a_vacancy_is_held_by_nobody() -> None:
    chart = {
        entry["id"]: entry
        for entry in orgchart.chart(
            [
                _office("treasurer", holder=VACANT),
                _office("secretary", holder="dle"),
                Body(id="legal", kind=Kind.BOARD_COMMITTEE, name="Legal Affairs", chair=VACANT),
            ]
        )
    }

    assert chart["treasurer"]["holder"] is None
    assert chart["secretary"]["holder"] == "dle"
    assert chart["legal"]["holder"] is None


def test_the_board_heads_the_chart_whether_or_not_the_record_holds_it_and_the_rest_are_in_name_order() -> None:
    bodies = [_office("treasurer"), _office("secretary"), _office("president")]

    without = orgchart.chart(bodies)
    held = orgchart.chart([*bodies, Body(id=BOARD, kind=Kind.BOARD, name="Board of Directors", chair="halldor")])

    assert [entry["id"] for entry in without] == [BOARD, "president", "secretary", "treasurer"]
    assert [entry["id"] for entry in held] == [BOARD, "president", "secretary", "treasurer"]
    assert (without[0]["holder"], held[0]["holder"]) == (None, "halldor")


def test_a_president_s_committee_has_no_line_by_kind_with_no_president_on_the_chart() -> None:
    committee = Body(id="brand", kind=Kind.PRESIDENTS_COMMITTEE, name="Brand Management")
    ended = _office("president", retired="2025-01-01")

    [_board, entry] = orgchart.chart([committee, ended])

    assert _line(entry) == (None, "unknown")


def test_a_pmc_and_a_body_that_has_ended_are_no_entry() -> None:
    bodies = [
        Body(id="arbustum", kind=Kind.PMC, name="Arbustum"),
        _office("treasurer", retired="2025-01-01"),
        Body(id="legal", kind=Kind.BOARD_COMMITTEE, name="Legal Affairs", retired="2025-01-01"),
        _office("secretary"),
    ]

    assert [entry["id"] for entry in orgchart.chart(bodies)] == [BOARD, "secretary"]


# --- before the record is read, and what is read for it ---------------------------------------------


class _Refused:
    """A lock nobody may take: a read anybody may make neither seeds the record nor waits on its writes."""

    async def __aenter__(self) -> None:
        raise AssertionError("a public read took the roster's lock")

    async def __aexit__(self, *_: object) -> None:
        return None


async def test_before_the_record_is_read_the_chart_is_503_and_seeds_nothing(running_app, monkeypatch) -> None:
    async with running_app.app_context():
        assert not await store.is_seeded(), "the app has read the record already, so this covers nothing"

    async def seed(*_: object, **__: object) -> None:
        raise AssertionError("a public read seeded the record")

    monkeypatch.setattr(store, "LOCK", _Refused())
    monkeypatch.setattr(store, "seed", seed)
    response = await running_app.test_client().get("/api/roster/orgchart")

    assert response.status_code == 503, await response.get_data(as_text=True)
    assert response.headers["Cache-Control"] == "no-store"
    async with running_app.app_context():
        assert not await store.is_seeded()


async def test_the_chart_reads_no_pmc_s_document_nor_an_ended_body_s(seeded, running_app) -> None:
    """Each is a document no body validates as: read, it would answer 500."""
    async with running_app.app_context(), database.session() as session:
        session.add(RosterBody(id="zzpmc", kind="pmc", current=True, document={"not": "a body"}))
        session.add(RosterBody(id="zzended", kind="executive-office", current=False, document={"not": "a body"}))
        await session.commit()

    chart = await _chart(running_app)

    assert "zzpmc" not in chart
    assert "zzended" not in chart


# --- the order, and which office is an assistant -----------------------------------------------------


async def test_the_fixture_s_chart_is_the_board_and_then_name_order(seeded, running_app) -> None:
    assert list(await _chart(running_app)) == [
        BOARD,
        "assistant-secretary",
        "assistant-treasurer",
        "assistant-legal",
        "boardchair",
        "brand",
        "comdev",
        "concom",
        "dataprivacy",
        "diversity",
        "ecmarelations",
        "executive-vice-president",
        "fundraising",
        "infrastructure",
        "infrastructureadministrator",
        "jakartaeerelations",
        "legal",
        "marketingandpublicity",
        "president",
        "publicaffairs",
        "secretary",
        "security",
        "sponsorrelations",
        "tooling",
        "tac",
        "treasurer",
        "vicechair",
        "w3crelations",
    ]


def test_name_order_is_whatever_the_case_and_then_by_id() -> None:
    bodies = [
        Body(id="gamma", kind=Kind.ADDITIONAL_OFFICE, name="Gamma"),
        Body(id="beta", kind=Kind.ADDITIONAL_OFFICE, name="beta"),
        Body(id="alpha2", kind=Kind.ADDITIONAL_OFFICE, name="Alpha"),
        Body(id="alpha1", kind=Kind.ADDITIONAL_OFFICE, name="Alpha"),
    ]

    assert [entry["id"] for entry in orgchart.chart(bodies)] == [BOARD, "alpha1", "alpha2", "beta", "gamma"]


@pytest.mark.parametrize(
    ("name", "line"),
    [
        ("assistant secretary", (BOARD, "default")),
        ("ASSISTANT TREASURER", (BOARD, "default")),
        ("Assistantship Officer", (BOARD, "kind")),
        ("Vice President, Assistant Affairs", (BOARD, "kind")),
    ],
)
def test_an_assistant_is_an_executive_office_whose_name_begins_with_the_word(name: str, line: tuple) -> None:
    [_board, entry] = orgchart.chart([Body(id="office", kind=Kind.EXECUTIVE_OFFICE, name=name)])

    assert _line(entry) == line


@pytest.mark.parametrize(
    ("name", "principal"),
    [
        ("Assistant Secretary", "secretary"),
        ("Assistant V.P. Legal Affairs", "legal"),
        ("Assistant Vice President, Security", "security"),
        ("assistant vice president security", "security"),
        ("Assistant Treasurer", BOARD),
    ],
    ids=["executive", "V.P.", "Vice President,", "in other case", "a principal not on the chart"],
)
def test_an_assistant_with_no_line_reports_by_default_to_the_body_it_assists(name: str, principal: str) -> None:
    bodies = [
        _office("secretary"),
        Body(id="legal", kind=Kind.ADDITIONAL_OFFICE, name="Legal Affairs"),
        Body(id="security", kind=Kind.ADDITIONAL_OFFICE, name="Security"),
        Body(id="assistant", kind=Kind.ADDITIONAL_OFFICE, name=name),
    ]

    entry = next(entry for entry in orgchart.chart(bodies) if entry["id"] == "assistant")

    assert _line(entry) == (principal, "default")


@pytest.mark.parametrize(
    ("principal", "assistant"),
    [
        ("Vice President, W3C Relations", "Assistant Vice President, W3C Relations"),
        ("V.P. W3C Relations", "Assistant V.P. W3C Relations"),
        ("W3C Relations ", "Assistant V.P. W3C Relations"),
    ],
    ids=["Vice President, on both", "V.P. on both", "a trailing space"],
)
def test_an_assistant_finds_its_principal_whatever_title_either_name_leads_with(principal: str, assistant: str) -> None:
    bodies = [
        Body(id="w3c", kind=Kind.ADDITIONAL_OFFICE, name=principal),
        Body(id="assistant", kind=Kind.ADDITIONAL_OFFICE, name=assistant),
    ]

    entry = next(entry for entry in orgchart.chart(bodies) if entry["id"] == "assistant")

    assert _line(entry) == ("w3c", "default")


def test_an_assistant_of_a_name_two_bodies_have_reports_to_the_office() -> None:
    bodies = [
        Body(id="aa-legal", kind=Kind.BOARD_COMMITTEE, name="Legal Affairs"),
        Body(id="zz-legal", kind=Kind.ADDITIONAL_OFFICE, name="Legal Affairs"),
        Body(id="assistant", kind=Kind.ADDITIONAL_OFFICE, name="Assistant V.P. Legal Affairs"),
    ]

    entry = next(entry for entry in orgchart.chart(bodies) if entry["id"] == "assistant")

    assert _line(entry) == ("zz-legal", "default")


def test_an_office_with_no_line_reports_by_default_to_the_board_and_a_resolution_s_line_wins() -> None:
    bodies = [
        Body(id="rai", kind=Kind.ADDITIONAL_OFFICE, name="Responsible AI"),
        Body(id="ospo", kind=Kind.ADDITIONAL_OFFICE, name="OSPO", reports_to="president"),
        _office("president"),
    ]

    chart = {entry["id"]: entry for entry in orgchart.chart(bodies)}

    assert (_line(chart["rai"]), _line(chart["ospo"])) == ((BOARD, "default"), ("president", "resolution"))
