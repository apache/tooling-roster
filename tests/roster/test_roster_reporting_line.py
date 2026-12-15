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

"""The line an office reports on: on the record from 1.4, set by the board records feed's `reports_to`,
kept over a reading of the files and a rename, and logged as an event rather than as a change on the
roster's own feed. See "Whom an office reports to" in docs/roster-service.md."""

from __future__ import annotations

import datetime
import json
import pathlib
from typing import Any

import jsonschema
import pydantic
import pytest

from app import config
from app.actions import board_record_client
from app.roster import change_feed, feed, store
from app.roster import service as roster_service
from app.roster.record import BOARD, Body, Kind
from app.roster.tables import ConsumptionState
from app.roster.working_copy import File
from tests.fakes import roles

SCHEMA = pathlib.Path(__file__).parents[2] / "schema"
MEETING = "2025-06-18"
LATER = "2025-07-16"
AUGUST = "2025-08-20"
SEPTEMBER = "2025-09-17"
PRESIDENT = "president"
"""The President's office, as the fixture's executive officers give it an id - and the feed's word for it."""


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published, for the first read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


@pytest.fixture
async def roster(running_app) -> Any:
    """The roster seeded from the fixture's committee-info, inside the running app, its lock held."""
    async with running_app.app_context():
        async with store.LOCK:
            yield await feed.ensure_seeded()


@pytest.fixture
async def seeded(running_app) -> Any:
    """The same, the lock free for what takes it: a reading of the files."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        yield


def _schema(name: str) -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(json.loads((SCHEMA / name).read_text()))


def _document(*decisions: dict[str, Any], meeting: str = MEETING) -> dict[str, Any]:
    return {"meeting": meeting, "sequence": 1, "decisions": list(decisions), "appointments": []}


def _created(office: str, name: str, line: str) -> dict[str, Any]:
    """A decision creating an office, filed under it, with the line its clause set."""
    return {
        "title": f"Establish the Office of Vice President, {name}",
        "entity": office,
        "reports_to": line,
        "actions": [{"verb": "establish-office", "project": office, "name": name, "holder": "jgenender"}],
    }


def _moved(office: str, line: str) -> dict[str, Any]:
    """A decision that only sets the line of an office: no action, as 2019-12-18's 7B has none."""
    return {"title": f"Set the line of {office}", "entity": office, "reports_to": line}


def _ended(office: str) -> dict[str, Any]:
    return {"title": f"Terminate the Office of {office}", "actions": [{"verb": "terminate-office", "project": office}]}


def _lines(made: list[store.Change]) -> list[tuple[str, str]]:
    return [(c.body_id, c.summary.split(":")[0]) for c in made if c.summary.startswith("reports to")]


def _laid(roster: store.Roster, *decisions: dict[str, Any], meeting: str = MEETING) -> list[str]:
    """What the record did not keep of these decisions' lines, refusing nothing."""
    noted: list[str] = []
    _made, _vacated, refused = feed.apply_document(roster, _document(*decisions, meeting=meeting), noted=noted)
    assert refused == []
    return noted


async def _applied(document: dict[str, Any]) -> tuple[ConsumptionState, str | None]:
    publication = board_record_client.Publication(
        agenda_id=document["meeting"], sequence=1, published_at=datetime.datetime.now(datetime.UTC)
    )
    return await feed._apply(publication, document)


# --- the record ---------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", [Kind.EXECUTIVE_OFFICE, Kind.ADDITIONAL_OFFICE])
def test_an_office_with_a_line_is_1_4_and_newer_than_1_3(kind: Kind) -> None:
    office = Body(id="w3crelations", kind=kind, name="W3C Relations", reports_to=PRESIDENT, reports_to_since=MEETING)
    document = office.document()

    assert (document["reports_to"], document["reports_to_since"]) == ("president", MEETING)
    assert document["schema"] == {"major": 1, "minor": 4}
    assert _schema("roster-1.4.json").is_valid(document)
    assert _schema("roster-1.json").is_valid(document)
    assert not _schema("roster-1.3.json").is_valid(document), "1.3 does not know reports_to"


@pytest.mark.parametrize(
    ("kind", "line"),
    [
        (Kind.PMC, {"reports_to": BOARD}),
        (Kind.BOARD_COMMITTEE, {"reports_to": BOARD}),
        (Kind.PRESIDENTS_COMMITTEE, {"reports_to": PRESIDENT}),
        (Kind.BOARD, {"reports_to": BOARD}),
        (Kind.ADDITIONAL_OFFICE, {"reports_to": "Vice President, Security"}),
        (Kind.ADDITIONAL_OFFICE, {"reports_to_since": MEETING}),
        (Kind.ADDITIONAL_OFFICE, {"reports_to": BOARD, "reports_to_since": "18/06/2025"}),
    ],
)
def test_the_model_refuses_a_line_the_strict_schema_refuses(kind: Kind, line: dict[str, str]) -> None:
    """A line is an office's, names a body by its id, and its day is only beside it. The service validates
    with the model, and the schema is the contract: they must not drift."""
    document = {"schema": {"major": 1, "minor": 4}, "id": "kununu", "kind": str(kind), "name": "Kununu", **line}

    assert not _schema("roster-1.4.json").is_valid(document)
    with pytest.raises(pydantic.ValidationError):
        Body.model_validate(document)


# --- the feed -----------------------------------------------------------------------------------


async def test_an_office_the_board_creates_reports_on_the_line_its_decision_set(roster) -> None:
    assert PRESIDENT in roster.bodies, "the fixture has no President's office, so this covers less than it says"

    made, _, refused = feed.apply_document(
        roster,
        _document(
            _created("responsibleai", "Responsible AI", "board"),
            _created("recordsstewardship", "Records Stewardship", "president"),
            _created("assistantvicepresidentw3crelations", "Assistant Vice President, W3C Relations", "w3crelations"),
        ),
    )

    assert refused == []
    lines = {office: roster.bodies[office].reports_to for office, _ in _lines(made)}
    assert lines == {
        "responsibleai": BOARD,
        "recordsstewardship": PRESIDENT,
        "assistantvicepresidentw3crelations": "w3crelations",
    }
    assert roster.bodies["responsibleai"].reports_to_since == MEETING


async def test_an_assistant_created_before_its_principal_reports_to_it(roster) -> None:
    """A meeting's lines are laid once all its decisions' actions are: an assistant can come first on the
    agenda."""
    noted = _laid(
        roster, _created("assistantvicepresidentx", "Assistant Vice President, X", "x"), _created("x", "X", "board")
    )

    assert noted == []
    assert (roster.bodies["assistantvicepresidentx"].reports_to, roster.bodies["x"].reports_to) == ("x", BOARD)


async def test_a_committee_the_board_turns_into_an_office_reports_on_the_line_set(roster) -> None:
    decision = {
        "title": "Establish the Office of Vice President, Boyau and Terminate the Apache Boyau Project Management Committee",
        "entity": "boyau",
        "reports_to": "president",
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

    _, _, refused = feed.apply_document(roster, _document(decision))

    assert refused == []
    assert (roster.bodies["boyau"].kind, roster.bodies["boyau"].reports_to) == (Kind.ADDITIONAL_OFFICE, PRESIDENT)


async def test_a_refused_decision_sets_no_line(roster) -> None:
    """One vote adopted everything the decision says: where the record refuses its actions, it keeps none of
    it, the line included."""
    renamed_onto_another = {
        "verb": "rename",
        "project": "arbustum",
        "previous": "boyau",
        "previous_name": "Boyau",
        "name": "Arbustum",
    }
    decision = {**_moved("w3crelations", "board"), "actions": [renamed_onto_another]}
    noted: list[str] = []

    _, _, refused = feed.apply_document(roster, _document(decision), noted=noted)

    assert len(refused) == 1 and noted == []
    assert roster.bodies["w3crelations"].reports_to is None


async def test_a_later_decision_moves_the_line_of_an_office_that_exists(roster) -> None:
    """2019-12-18's 7B moved Data Privacy, created at the direction of the board, to the President: the
    newest line the board set is the office's."""
    _laid(roster, _moved("w3crelations", "board"))

    made, _, refused = feed.apply_document(roster, _document(_moved("w3crelations", "president"), meeting=LATER))

    assert refused == []
    assert (roster.bodies["w3crelations"].reports_to, roster.bodies["w3crelations"].reports_to_since) == (
        PRESIDENT,
        LATER,
    )
    assert _lines(made) == [("w3crelations", "reports to president")]
    again, _, _ = feed.apply_document(roster, _document(_moved("w3crelations", "president"), meeting=LATER))
    assert again == [], "a line the record already has changes nothing"


async def test_a_meeting_published_again_after_a_later_one_does_not_move_the_line_back(roster) -> None:
    """A resolution carried out late publishes its meeting's whole record again, after a later meeting moved
    the line: the newest adopted decision is still the line."""
    _laid(roster, _moved("w3crelations", "president"), meeting=LATER)

    noted = _laid(roster, _moved("w3crelations", "board"))

    assert (roster.bodies["w3crelations"].reports_to, roster.bodies["w3crelations"].reports_to_since) == (
        PRESIDENT,
        LATER,
    )
    assert noted == [
        f"the line of w3crelations to board set on {MEETING}: the line to president set on {LATER} is newer"
    ]


async def test_the_later_of_two_decisions_in_a_meeting_has_the_last_word(roster) -> None:
    noted = _laid(roster, _moved("w3crelations", "board"), _moved("w3crelations", "president"))

    assert noted == []
    assert roster.bodies["w3crelations"].reports_to == PRESIDENT


@pytest.mark.parametrize(
    ("office", "line", "why"),
    [
        ("nonesuch", BOARD, "the roster has no office nonesuch"),
        ("arbustum", BOARD, "the roster has no office arbustum"),
        ("w3crelations", "apacheincubator", "the roster has no office apacheincubator"),
        ("w3crelations", "arbustum", "the roster has no office arbustum"),
        ("w3crelations", "w3crelations", "w3crelations cannot report to itself"),
    ],
    ids=["no such office", "a committee", "to no such body", "to a committee", "to itself"],
)
async def test_a_line_the_record_cannot_keep_is_not_kept_and_said(roster, office: str, line: str, why: str) -> None:
    """As `merged_into` is: "the Vice President, Apache Incubator" reads as an id no body has. A line ends at the
    board or at an office - the President's among them."""
    noted = _laid(roster, _moved(office, line))

    assert noted == [f"the line of {office} to {line} set on {MEETING}: {why}"]
    assert office not in roster.bodies or roster.bodies[office].reports_to is None


async def test_a_line_that_closes_a_loop_is_not_kept(roster) -> None:
    """The org chart follows the lines up to the board, and a loop has no top."""
    _laid(roster, _moved("w3crelations", "jakartaeerelations"), _moved("jakartaeerelations", PRESIDENT))

    noted = _laid(roster, _moved(PRESIDENT, "w3crelations"))

    assert noted == [
        f"the line of president to w3crelations set on {MEETING}: "
        "w3crelations reports to president, by its own line or through others"
    ]
    assert roster.bodies[PRESIDENT].reports_to is None


@pytest.mark.parametrize("which", ["the office", "the office it reports to"])
async def test_a_line_on_or_to_an_ended_office_is_not_kept(roster, which: str) -> None:
    ended = "w3crelations" if which == "the office" else "jakartaeerelations"
    _laid(roster, _ended(ended))

    noted = _laid(roster, _moved("w3crelations", "jakartaeerelations"), meeting=LATER)

    assert noted == [f"the line of w3crelations to jakartaeerelations set on {LATER}: {ended} has ended"]
    assert roster.bodies["w3crelations"].reports_to is None


async def test_a_line_not_kept_is_no_reason_the_apply_sets_a_resolution_aside(roster) -> None:
    """Of record, the apply lays each resolution over a trial of the record and sets aside one the roster
    refuses any of. An assistant created a resolution before its principal names an office the trial does not
    hold yet. The office is created all the same - a missing line is never a reason the resolution did not
    happen."""
    from app.roster import rendering, trial

    assert roster.layout is not None
    tried = trial.Trial(roster, await rendering.named(roster.bodies, roster.layout))

    assert tried.lay(_document(_created("assistantvicepresidentx", "Assistant Vice President, X", "x"))) == []


async def test_a_line_to_the_board_is_kept_with_no_board_in_the_record(roster) -> None:
    """committee-info.txt without its directors table has no board in the record, and `board` is still its id."""
    del roster.bodies[BOARD]

    noted = _laid(roster, _moved("w3crelations", "board"))

    assert noted == []
    assert roster.bodies["w3crelations"].reports_to == BOARD


async def test_the_same_line_set_again_at_a_later_meeting_moves_its_day_on(roster) -> None:
    """Restated at a later meeting, the line is that meeting's: a meeting between the two, published again,
    does not move it."""
    _laid(roster, _moved("w3crelations", "board"))
    _laid(roster, _moved("w3crelations", "board"), meeting=AUGUST)

    noted = _laid(roster, _moved("w3crelations", "president"), meeting=LATER)

    assert (roster.bodies["w3crelations"].reports_to, roster.bodies["w3crelations"].reports_to_since) == (BOARD, AUGUST)
    assert noted == [
        f"the line of w3crelations to president set on {LATER}: the line to board set on {AUGUST} is newer"
    ]


async def test_a_line_already_held_from_the_same_meeting_is_not_said_again(roster) -> None:
    """A meeting published again carries every line it set: one whose office or target has ended since is
    already on the record, and the run says nothing of it."""
    _laid(roster, _moved("jakartaeerelations", "w3crelations"))
    _laid(roster, _ended("w3crelations"), meeting=LATER)

    noted = _laid(roster, _moved("jakartaeerelations", "w3crelations"))

    assert noted == []
    assert roster.bodies["jakartaeerelations"].reports_to == "w3crelations"


async def test_a_line_from_before_the_office_was_created_again_is_not_its_own(roster) -> None:
    """An office ended and created again under its id is a new office: a meeting published again from before
    it was created does not give it its predecessor's line."""
    _laid(roster, _created("xoff", "X", "president"), meeting=LATER)
    _laid(roster, _ended("xoff"), meeting=AUGUST)
    created_again = {
        "title": "Establish the Office of Vice President, X",
        "actions": [{"verb": "establish-office", "project": "xoff", "name": "X", "holder": "jgenender"}],
    }
    _laid(roster, created_again, meeting=SEPTEMBER)

    noted = _laid(roster, _created("xoff", "X", "president"), meeting=LATER)

    assert roster.bodies["xoff"].reports_to is None
    assert noted == [f"the line of xoff to president set on {LATER}: xoff was created on {SEPTEMBER}, after it"]


async def test_two_offices_swap_places_in_one_meeting(roster) -> None:
    """Laid in the order the meeting took them, the first line would close a loop the second one opens."""
    _laid(roster, _moved("jakartaeerelations", "w3crelations"))

    noted = _laid(
        roster, _moved("w3crelations", "jakartaeerelations"), _moved("jakartaeerelations", "board"), meeting=LATER
    )

    assert noted == []
    lines = (roster.bodies["w3crelations"].reports_to, roster.bodies["jakartaeerelations"].reports_to)
    assert lines == ("jakartaeerelations", BOARD)


async def test_a_line_a_later_decision_of_the_meeting_replaced_is_not_tried_again(roster) -> None:
    _laid(roster, _moved("jakartaeerelations", "w3crelations"))

    noted = _laid(roster, _moved("w3crelations", "jakartaeerelations"), _moved("w3crelations", "board"), meeting=LATER)

    assert noted == []
    assert roster.bodies["w3crelations"].reports_to == BOARD


async def test_the_lines_stop_at_an_ended_office(roster) -> None:
    """A line is not refused for one of an ended office: the chart stops there, and a loop through it is not
    looked for."""
    _laid(roster, _created("eoff", "E", "w3crelations"), _moved("jakartaeerelations", "eoff"))
    _laid(roster, _ended("eoff"), meeting=LATER)

    noted = _laid(roster, _moved("w3crelations", "jakartaeerelations"), meeting=AUGUST)

    assert noted == []
    assert roster.bodies["w3crelations"].reports_to == "jakartaeerelations"


@pytest.mark.parametrize("ended", [False, True], ids=["a current office", "an ended office"])
async def test_a_line_whose_target_a_meeting_took_away_is_taken_off_and_said(roster, ended: bool) -> None:
    """A PMC established under the id of an ended office leaves the lines to it ending at a committee. The
    office the line is on may have ended as well: its line goes all the same."""
    _laid(roster, _moved("jakartaeerelations", "w3crelations"))
    _laid(roster, _ended("w3crelations"), *([_ended("jakartaeerelations")] if ended else []), meeting=LATER)
    established = {
        "title": "Establish the Apache W3crelations Project",
        "actions": [
            {
                "verb": "establish",
                "project": "w3crelations",
                "name": "W3crelations",
                "chair": "jgenender",
                "members": ["jgenender"],
            }
        ],
    }
    noted: list[str] = []

    made, _, _ = feed.apply_document(roster, _document(established, meeting=AUGUST), noted=noted)

    assert roster.bodies["w3crelations"].kind == Kind.PMC
    jakarta = roster.bodies["jakartaeerelations"]
    assert (jakarta.reports_to, jakarta.reports_to_since) == (None, None)
    assert noted == [
        "the line of jakartaeerelations to w3crelations taken off: the roster holds no office w3crelations"
    ]
    assert "jakartaeerelations" in {c.body_id for c in made}, "saved, as only a body a change names is"


# --- at rest ------------------------------------------------------------------------------------


def test_a_line_set_or_moved_is_no_change_on_the_roster_s_own_feed() -> None:
    """The directory acts on that feed, and raises on a kind of change it does not know."""
    office = Body(id="w3crelations", kind=Kind.ADDITIONAL_OFFICE, name="W3C Relations", holder="eberzins")
    to_the_board = office.model_copy(update={"reports_to": BOARD, "reports_to_since": MEETING})

    assert change_feed.between(office, to_the_board) == []
    moved = office.model_copy(update={"reports_to": PRESIDENT, "reports_to_since": LATER})
    assert change_feed.between(to_the_board, moved) == []


async def test_a_line_from_the_feed_is_an_event_and_reaches_nobody_on_the_roster_s_feed(seeded) -> None:
    logged = len(await roster_service.get_roster_changes())

    assert await _applied(_document(_moved("w3crelations", "president"))) == (ConsumptionState.APPLIED, None)

    assert (await store.load()).bodies["w3crelations"].reports_to == PRESIDENT
    assert len(await roster_service.get_roster_changes()) == logged, "the directory reads this log"
    [event] = [e for e in await roster_service.get_roster_events("w3crelations") if e.source == "feed"]
    assert (event.summary, event.publication) == ("reports to president: Set the line of w3crelations", f"{MEETING}/1")


async def test_a_line_the_roster_does_not_keep_is_said_on_the_run(seeded) -> None:
    state, detail = await _applied(_document(_moved("w3crelations", "nonesuch")))

    assert (state, detail) == (
        ConsumptionState.APPLIED,
        f"not kept: the line of w3crelations to nonesuch set on {MEETING}: the roster has no office nonesuch",
    )


async def test_a_reading_of_the_files_keeps_the_line(seeded) -> None:
    """committee-info.txt has no line: read back without the record's, every office would lose its own."""
    await _applied(_document(_moved("w3crelations", "president")))
    events = len(await roster_service.get_roster_events("w3crelations"))

    await feed.reread()

    w3crelations = (await store.load()).bodies["w3crelations"]
    assert (w3crelations.reports_to, w3crelations.reports_to_since) == (PRESIDENT, MEETING)
    assert len(await roster_service.get_roster_events("w3crelations")) == events, "nothing read changed it"


async def test_a_line_to_an_office_ended_since_stays_over_a_reading(seeded) -> None:
    """The record holds an ended office whole: a line to it ends at an office the record holds, and the chart
    stops there."""
    await _applied(_document(_moved("jakartaeerelations", "w3crelations")))
    await _applied(_document(_ended("w3crelations"), meeting=LATER))

    await feed.reread()

    bodies = (await store.load()).bodies
    assert not bodies["w3crelations"].current
    assert bodies["jakartaeerelations"].reports_to == "w3crelations"


def _files_edited(working_copy: pathlib.Path, edits: list[tuple[str, str, str]]) -> None:
    """committee-info as the roster's working copy has it, edited round the roster: `(file, old, new)`, each old
    text replaced wherever it is - and there, or the edit says nothing."""
    board = working_copy / "committers" / "board"
    texts = {file.value: (board / file.value).read_text(encoding="utf-8") for file in File}
    for name, old, new in edits:
        assert old in texts[name], f"the fixture's {name} has no {old!r}"
        texts[name] = texts[name].replace(old, new)
    for name, text in texts.items():
        (board / name).write_text(text, encoding="utf-8")


_W3C_YAML = (
    "  w3crelations:\n    :name: W3C Relations\n"
    "    :site: https://www.apache.org/foundation/foundation-projects.html#w3c\n"
    "    :description: Liaison between the ASF and the World Wide Web Consortium\n"
)


@pytest.mark.parametrize("ended", [False, True], ids=["a current office", "an ended office"])
async def test_an_office_renamed_in_the_files_takes_every_line_that_names_it_along(
    seeded, working_copy, ended: bool
) -> None:
    """The board's rename verb renames a PMC, which no line ends at: an office is renamed by hand. An ended
    office is the record's whole, and its line follows all the same."""
    await _applied(_document(_moved("jakartaeerelations", "w3crelations")))
    if ended:
        await _applied(_document(_ended("jakartaeerelations"), meeting=LATER))
        assert not (await store.load()).bodies["jakartaeerelations"].current
    _files_edited(
        working_copy,
        [
            ("committee-info.txt", "    W3C Relations   ", "    Web Relations   "),
            ("committee-info.txt", "    W3C Relations\n", "    Web Relations\n"),
            (
                "committee-info.yaml",
                "  w3crelations:\n    :name: W3C Relations\n",
                "  webrelations:\n    :name: Web Relations\n    :previous_name: W3C Relations\n",
            ),
        ],
    )

    await feed.reread()

    bodies = (await store.load()).bodies
    assert "webrelations" in bodies and "w3crelations" not in bodies
    assert bodies["jakartaeerelations"].reports_to == "webrelations"


async def test_a_line_to_an_office_the_files_stop_listing_is_taken_off_and_said(seeded, working_copy) -> None:
    """The org chart follows every line to a body the record holds: one to an id it no longer holds would end
    nowhere."""
    await _applied(_document(_moved("jakartaeerelations", "w3crelations")))
    _files_edited(
        working_copy,
        [
            ("committee-info.txt", "    W3C Relations                 Evģenijs Bērziņš <eberzins@example.org>\n", ""),
            ("committee-info.txt", "    W3C Relations\n", ""),
            ("committee-info.yaml", _W3C_YAML, ""),
        ],
    )

    await feed.reread()

    bodies = (await store.load()).bodies
    assert "w3crelations" not in bodies
    assert (bodies["jakartaeerelations"].reports_to, bodies["jakartaeerelations"].reports_to_since) == (None, None)
    summaries = [e.summary for e in await roster_service.get_roster_events("jakartaeerelations") if e.source == "seed"]
    assert "its line to w3crelations taken off: the files list no office w3crelations" in summaries


async def test_an_office_the_files_list_as_a_committee_now_has_no_line(seeded, working_copy) -> None:
    """Taken off the officers' table and kept in the yaml, W3C Relations reads as a board committee: it has no
    line to carry, and a line to it ends at no office."""
    await _applied(_document(_moved("w3crelations", "board"), _moved("jakartaeerelations", "w3crelations")))
    _files_edited(
        working_copy,
        [("committee-info.txt", "    W3C Relations                 Evģenijs Bērziņš <eberzins@example.org>\n", "")],
    )

    await feed.reread()

    bodies = (await store.load()).bodies
    assert (bodies["w3crelations"].kind, bodies["w3crelations"].reports_to) == (Kind.BOARD_COMMITTEE, None)
    assert bodies["jakartaeerelations"].reports_to is None


async def test_the_record_serves_the_line(seeded, authenticated_client, monkeypatch) -> None:
    """jorn, a director, has an account, and holds neither role the roster gives."""
    await _applied(_document(_moved("w3crelations", "president")))
    roles.holding(monkeypatch, known=["jorn"])
    client = await authenticated_client("jorn")

    served = await (await client.get("/api/roster/record/w3crelations")).get_json()
    record = await (await client.get("/api/roster/record?documents=true")).get_json()

    assert served["reports_to"] == PRESIDENT
    [w3crelations] = [Body.model_validate(body) for body in record if body["id"] == "w3crelations"]
    assert w3crelations.reports_to == PRESIDENT
