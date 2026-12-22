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

"""The roster service: its record at rest, its two inputs, what it renders, and the flip.

`tests/roster/test_roster_committee_info.py` holds the reading and rendering of the two files; this holds
everything built on them - the schema the documents answer to, the store, the feed consumer, the
write API, reporter's history, the daily comparison with the files, and both halves of the flip. What BAT core
makes of the roster - its pages, its data bundle, its apply - is BAT's, and tested there.

The board records feed and the directory are their fakes on loopback: the directory knows `KNOWN`, and no admin.
"""

from __future__ import annotations

import datetime
import json
import pathlib
import re
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Final

import jsonschema
import pydantic
import pytest

from app import config
from app.actions import board_record_client
from app.directory import client as directory
from app.roster import changes, feed, files, reporter, store, working_copy
from app.roster import roles as roster_roles
from app.roster import service as roster_service
from app.roster import trial as roster_trial
from app.roster.record import Body, Kind, Membership
from app.roster.tables import ConsumptionState
from app.roster.working_copy import File
from tests.fakes.serving import Answer
from tests.roster import round_the_roster

if TYPE_CHECKING:
    from tests.fakes.board_records import BoardRecordsFake
    from tests.fakes.directory import DirectoryFake
    from tests.roster.round_the_roster import CommitteeInfoCopy

SCHEMA = pathlib.Path(__file__).parents[2] / "schema"
MEETING = "2025-06-18"

committee_info = round_the_roster.committee_info
"""The roster of record over its working copy: a fixture, which pytest finds by its name."""

KNOWN: Final = {
    "another": "An Other",
    "bt": "Brian Torphic",
    "eberzins": "Evģenijs Bērziņš",
    "halldor": "Heiðrós Halldórsson",
    "jorn": "Jessica Orn",
    "ked": "Αγαθάγγελος Κεδίκογλου",
    "kurt": "Kurt McCullough",
    "liam": "Liam Green",
    "nozer": "Noëlle Özer",
    "zulalila": "Zula Purdy",
}
"""Who has an account, by the name the directory gives: who signs in here with no role the test login grants - a
director, an officer, a chair - and who is new to the files, for the renderer to name."""


@pytest.fixture(autouse=True)
def _the_services_answer(app, board_records_fake, directory_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published until a test publishes, for the first read that
    seeds the roster and for each catch-up. The directory answers with an account for each of `KNOWN`, and no
    admin group: the roles are read from it as the app starts and again after each change."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    for uid, name in KNOWN.items():
        directory_fake.add(uid, name)
    # each admin group answered, and empty: unanswered, the admins would be unread, and every check a 503
    for group in directory.ADMIN_GROUPS:
        directory_fake.groups[group] = Answer(200, "application/json", [])


@pytest.fixture(autouse=True)
async def _the_roles_read(running_app, _the_services_answer) -> None:
    """The roles read before the test asks anything: the app's own first reading runs in a task of its own, and a
    request that came before it would find nobody known. Reading them twice reads the same."""
    async with running_app.app_context():
        await roster_roles.refresh()


def _published(fake: BoardRecordsFake, meeting: str, *decisions: dict[str, Any]) -> None:
    """A publication of `meeting` with these decisions in the feed's fake, as its next sequence."""
    fake.publish(
        {
            "schema": {"major": 2, "minor": 1},
            "meeting": meeting,
            "origin": "authored" if decisions else "derived",
            "published": f"{meeting}T21:30:00Z",
            "sequence": 1,
            "decisions": list(decisions),
            "appointments": [],
        }
    )


@pytest.fixture
async def roster(running_app) -> Any:
    """The roster seeded from the fixture's committee-info, inside the running app."""
    async with running_app.app_context():
        async with store.LOCK:
            yield await feed.ensure_seeded()


def _schema(name: str) -> jsonschema.Draft202012Validator:
    return jsonschema.Draft202012Validator(json.loads((SCHEMA / name).read_text()))


# --- the schema ---------------------------------------------------------------------------------


async def test_every_document_answers_to_both_schemas(roster) -> None:
    strict, permissive = _schema("roster-1.4.json"), _schema("roster-1.json")
    for body in roster.bodies.values():
        document = body.document()
        assert strict.is_valid(document), f"{body.id}: {next(strict.iter_errors(document)).message}"
        assert permissive.is_valid(document)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("chair", "Not A Uid"),
        ("established", "01/2002"),
        ("name", ""),
        ("colour", "blue"),
    ],
)
def test_the_model_refuses_what_the_strict_schema_refuses(field: str, value: Any) -> None:
    """The service validates with the model, and the schema is the contract; they must not drift."""
    document = {"schema": {"major": 1, "minor": 0}, "id": "kununu", "kind": "pmc", "name": "Kununu", field: value}

    assert not _schema("roster-1.0.json").is_valid(document)
    with pytest.raises(pydantic.ValidationError):
        Body.model_validate(document)


@pytest.mark.parametrize("day", ["2026-13-45", "2026-02-30", "2026-13"])
def test_the_model_refuses_a_day_the_calendar_does_not_have(day: str) -> None:
    """Stricter than the schema, which can say a day's shape and not that it exists."""
    with pytest.raises(pydantic.ValidationError):
        Body(id="kununu", kind=Kind.PMC, name="Kununu", established=day)


def test_a_newer_document_is_malformed_to_nobody_and_unaccounted_for_by_1_0() -> None:
    newer = {"schema": {"major": 1, "minor": 1}, "id": "kununu", "kind": "pmc", "name": "Kununu", "colour": "blue"}

    assert _schema("roster-1.json").is_valid(newer)
    assert not _schema("roster-1.0.json").is_valid(newer)


def test_a_committee_that_became_an_office_is_1_2_and_newer_than_1_1() -> None:
    body = Body(
        id="arbustum",
        kind=Kind.ADDITIONAL_OFFICE,
        name="Arbustum",
        holder="bt",
        established="2002-01",
        office_since="2026-11-18",
    )

    assert _schema("roster-1.2.json").is_valid(body.document())
    assert _schema("roster-1.json").is_valid(body.document())
    assert not _schema("roster-1.1.json").is_valid(body.document()), "1.1 does not know office_since"


def test_an_office_carries_no_pmc_and_an_unrenamed_body_no_history() -> None:
    office = Body(id="treasurer", kind=Kind.EXECUTIVE_OFFICE, name="Treasurer", holder="kurt")

    assert set(office.document()) == {"schema", "id", "kind", "name", "holder"}


# --- the store ----------------------------------------------------------------------------------


async def test_what_is_stored_is_what_renders_the_files(roster) -> None:
    loaded = await store.load()

    assert loaded.bodies == roster.bodies
    assert await files.differences(loaded) == {}


async def test_a_renamed_body_leaves_its_old_id_behind(roster) -> None:
    changes.rename(roster.bodies, previous="boyau", project="causeway", name="Causeway", on=MEETING)
    await store.save(roster, [store.Change("causeway", "renamed")], store.Provenance("api"), removed=["boyau"])

    loaded = await store.load()
    assert "boyau" not in loaded.bodies
    assert loaded.bodies["causeway"].former[-1].id == "boyau"


# --- the feed -----------------------------------------------------------------------------------


def _document(*decisions: dict[str, Any], appointments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"meeting": MEETING, "sequence": 1, "decisions": list(decisions), "appointments": appointments or []}


def _action(verb: str, project: str, **action: Any) -> dict[str, Any]:
    return {"verb": verb, "project": project, **action}


def _decision(verb: str, project: str, **action: Any) -> dict[str, Any]:
    return {"title": f"{verb} {project}", "actions": [_action(verb, project, **action)]}


async def test_a_meeting_is_laid_over_the_roster(roster) -> None:
    made, vacated, refused = feed.apply_document(
        roster,
        _document(
            {
                **_decision("establish", "kununu", name="Kununu", chair="newchair", members=["newchair"]),
                "scope": "things",
            },
            _decision(
                "terminate", "boyau", destination={"kind": "project", "project": "arbustum", "members": ["zulalila"]}
            ),
            _decision("chair", "arbustum", chair="zulalila"),
            appointments=[{"office": "treasurer", "person": "newtreasurer", "verb": "appointed"}],
        ),
    )

    bodies = roster.bodies
    assert bodies["kununu"].chair == "newchair" and bodies["kununu"].description == "things"
    assert bodies["kununu"].pmc == [Membership(uid="newchair", joined=MEETING)]
    assert bodies["boyau"].retired == MEETING and bodies["boyau"].merged_into == "arbustum"
    assert "zulalila" in bodies["arbustum"].members()
    assert bodies["arbustum"].chair == "zulalila"
    assert bodies["treasurer"].holder == "newtreasurer"
    assert {c.body_id for c in made} == {"kununu", "boyau", "arbustum", "treasurer"}
    assert vacated == [] and refused == []


async def test_a_seat_the_board_fills_and_one_a_director_leaves_reach_the_board(roster) -> None:
    """The feed files a seat on the board under `DIRECTOR_SEATS`; the record's board is `board`."""
    from app.actions.board_record_client import DIRECTOR_SEATS
    from app.roster.record import BOARD

    made, _, _ = feed.apply_document(
        roster,
        _document(
            appointments=[
                {"office": DIRECTOR_SEATS, "person": "ked", "verb": "resigned"},
                {"office": DIRECTOR_SEATS, "person": "newdirector", "verb": "appointed"},
            ]
        ),
    )

    board = roster.bodies[BOARD]
    assert board.members() == ["halldor", "jorn", "newdirector"]
    assert next(m for m in board.pmc if m.uid == "ked").left == MEETING
    assert [c.summary for c in made] == [
        f"ked left the board on {MEETING}",
        f"newdirector seated as a director on {MEETING}",
    ]


async def test_an_office_the_board_creates_and_one_it_ends_reach_the_roster(roster) -> None:
    """1.5's two verbs: until them, the feed could say who held an office and not that it existed."""
    made, _, _ = feed.apply_document(
        roster,
        _document(
            _decision("establish-office", "responsibleai", name="Responsible AI", holder="jgenender"),
            _decision("terminate-office", "w3crelations", name="W3C Relations"),
        ),
    )

    created = roster.bodies["responsibleai"]
    assert (created.kind, created.holder, created.established) == (Kind.ADDITIONAL_OFFICE, "jgenender", MEETING)
    assert roster.bodies["w3crelations"].retired == MEETING
    assert {c.body_id for c in made} == {"responsibleai", "w3crelations"}


async def test_an_office_under_a_current_committee_s_id_is_refused_and_said(roster) -> None:
    """Not read as already there: the committee is, and the office never would be."""
    made, _, refused = feed.apply_document(
        roster, _document(_decision("establish-office", "boyau", name="Boyau", holder="jgenender"))
    )

    assert made == []
    assert len(refused) == 1 and "boyau" in refused[0]
    assert roster.bodies["boyau"].kind == Kind.PMC


def _boyau_taken_over() -> dict[str, Any]:
    return _document(
        {
            "title": "Establish the Office of Vice President, Boyau and Terminate the Apache Boyau Project Management Committee",
            "actions": [
                _action("terminate", "boyau", name="Boyau", destination={"kind": "office", "project": "boyau"}),
                _action("establish-office", "boyau", name="Boyau", holder="jgenender"),
            ],
        }
    )


async def test_a_committee_the_board_turns_into_an_office_stays_one_body(roster) -> None:
    """One resolution ends the PMC and creates the office that takes over its work under its id."""
    established = roster.bodies["boyau"].established
    members = roster.bodies["boyau"].members()
    assert members, "the fixture's Boyau has nobody on its PMC, so this covers less than it says"

    made, _, refused = feed.apply_document(roster, _boyau_taken_over())

    assert refused == []
    body = roster.bodies["boyau"]
    assert (body.kind, body.holder, body.current) == (Kind.ADDITIONAL_OFFICE, "jgenender", True)
    # the committee's history stays: when it began, and the day it became the office
    assert (body.established, body.office_since) == (established, MEETING)
    assert body.chair is None, "an office has a holder, not a chair"
    # its PMC ended that day, and stays as history
    assert body.members() == []
    assert all(m.left == MEETING for m in body.pmc if m.uid in members)
    assert {c.body_id for c in made} == {"boyau"}


async def test_a_taken_over_office_laid_over_again_changes_nothing(roster) -> None:
    """A publication carries the meeting's whole record, so every later one of that meeting carries the
    decision again: it finds the office there, and leaves its history alone."""
    feed.apply_document(roster, _boyau_taken_over())
    before = roster.bodies["boyau"].model_copy(deep=True)

    made, _, refused = feed.apply_document(roster, _boyau_taken_over())

    assert (made, refused) == ([], [])
    assert roster.bodies["boyau"] == before


async def test_a_pmc_ended_at_an_earlier_meeting_is_not_taken_over(roster) -> None:
    changes.terminate(roster.bodies, project="boyau", on="2020-01-15")

    made, _, refused = feed.apply_document(roster, _boyau_taken_over())

    assert made == []
    assert len(refused) == 1 and "boyau" in refused[0]
    assert roster.bodies["boyau"].kind == Kind.PMC and roster.bodies["boyau"].retired == "2020-01-15"


async def test_a_pmc_whose_works_go_nowhere_is_retired(roster) -> None:
    made, _, refused = feed.apply_document(
        roster, _document(_decision("terminate", "boyau", name="Boyau", destination={"kind": "none"}))
    )

    assert refused == []
    assert roster.bodies["boyau"].kind == Kind.PMC and roster.bodies["boyau"].retired == MEETING
    assert {c.body_id for c in made} == {"boyau"}


async def test_an_office_under_the_id_of_a_pmc_sent_to_the_attic_is_still_refused(roster) -> None:
    """Only a termination that hands the works to the office turns the committee into it: the same
    meeting ending a PMC and, separately, creating an office of its name is not that."""
    made, _, refused = feed.apply_document(
        roster,
        _document(
            _decision("terminate", "boyau", name="Boyau", destination={"kind": "attic"}),
            _decision("establish-office", "boyau", name="Boyau", holder="jgenender"),
        ),
    )

    assert len(refused) == 1 and "boyau" in refused[0]
    assert roster.bodies["boyau"].kind == Kind.PMC and roster.bodies["boyau"].retired == MEETING
    assert {c.body_id for c in made} == {"boyau"}


async def test_a_decision_one_of_whose_actions_is_refused_changes_nothing(roster) -> None:
    """One vote adopted every action, so the roster carries out all of them or none."""
    made, _, refused = feed.apply_document(
        roster,
        _document(
            {
                "title": "Terminate the Apache Boyau Project Management Committee and Establish the Office of Vice President, Arbustum",
                "actions": [
                    _action("terminate", "boyau", name="Boyau", destination={"kind": "attic"}),
                    _action("establish-office", "arbustum", name="Arbustum", holder="jgenender"),
                ],
            }
        ),
    )

    assert made == []
    assert len(refused) == 1 and "arbustum" in refused[0]
    assert roster.bodies["boyau"].current, "the termination went through without the office it came with"


async def test_a_meeting_the_files_already_carry_changes_nothing(roster) -> None:
    """What happens every time: BAT's apply writes the files before it publishes the record."""
    document = _document(
        _decision("chair", "arbustum", chair="bt"), _decision("terminate", "nonesuch", destination={"kind": "attic"})
    )

    made, _, _ = feed.apply_document(roster, document)

    assert made == []


async def test_a_rename_onto_another_bodys_id_is_refused_and_said(roster) -> None:
    made, _, refused = feed.apply_document(
        roster, _document(_decision("rename", "arbustum", previous="boyau", previous_name="Boyau", name="Arbustum"))
    )

    assert made == []
    assert refused == ["arbustum is already another body's id; boyau cannot be renamed onto it"]
    assert "boyau" in roster.bodies


async def test_publications_that_predate_the_seed_are_skipped(running_app, board_records_fake) -> None:
    async with running_app.app_context():
        _published(board_records_fake, MEETING)

        async with store.LOCK:
            await feed.ensure_seeded()

        [consumed] = await roster_service.get_feed_consumptions("roster")
        assert (consumed.agenda_id, consumed.state) == (MEETING, ConsumptionState.SKIPPED)


async def test_a_publication_after_the_seed_reaches_the_roster(roster, board_records_fake) -> None:
    _publish_a_chair_change(board_records_fake, MEETING, "zulalila")
    store.LOCK.release()
    try:
        await feed.catch_up()
    finally:
        await store.LOCK.acquire()

    assert (await store.load()).bodies["arbustum"].chair == "zulalila"
    [event] = [e for e in await roster_service.get_roster_events("arbustum") if e.source == "feed"]
    assert event.publication == f"{MEETING}/1"


# --- the write API ------------------------------------------------------------------------------


async def test_the_roster_serves_its_keys_as_its_schemas_write_them(roster, authenticated_client) -> None:
    """The app camel-cases every key it serialises. A body that became an office carries `office_since`,
    which the schemas name so: served as `officeSince`, a reader holding the schema finds nothing."""
    made, _, _ = feed.apply_document(roster, _boyau_taken_over())
    await store.save(roster, made, store.Provenance("feed"))
    client = await authenticated_client("jorn")

    boyau = await (await client.get("/api/roster/record/boyau")).get_json()

    assert (boyau.get("office_since"), "officeSince" in boyau) == (MEETING, False)
    assert boyau == roster.bodies["boyau"].document()


async def test_anyone_signed_in_reads_the_roster(authenticated_client) -> None:
    client = await authenticated_client("jorn")

    index = await (await client.get("/api/roster/record")).get_json()
    arbustum = await (await client.get("/api/roster/record/arbustum")).get_json()

    assert {"id": "treasurer", "kind": "executive-office", "name": "Treasurer", "current": True} in index
    assert arbustum["chair"] == "bt"
    assert (await client.get("/api/roster/record/nonesuch")).status_code == 404


@pytest.fixture
def of_record(committee_info: CommitteeInfoCopy, monkeypatch: pytest.MonkeyPatch) -> list[File]:
    """The roster of record (`committee_info`), and which of the two files each commit of committee-info wrote."""
    committed: list[File] = []
    files_of = working_copy.get()
    commit = files_of.commit

    async def counted(contents: dict[File, str], message: str) -> None:
        await commit(contents, message)
        committed.extend(contents)

    monkeypatch.setattr(files_of, "commit", counted)
    return committed


async def test_committers_are_the_records_own_from_the_start(authenticated_client) -> None:
    """The file has never carried them, so nothing waits for the flip to change them."""
    client = await authenticated_client("dle", roles="secretary")

    added = await client.post("/api/roster/record/arbustum/committers", json={"uid": "newbie", "joined": "2025-06-01"})
    removed = await client.delete("/api/roster/record/arbustum/committers/newbie?left=2025-06-20")

    assert added.status_code == 200 and removed.status_code == 200
    assert (await removed.get_json())["committers"] == [{"uid": "newbie", "joined": "2025-06-01", "left": "2025-06-20"}]
    events = [e for e in await roster_service.get_roster_events("arbustum") if e.source == "api"]
    assert [(e.by, e.summary) for e in events] == [
        ("dle", "newbie joined as a committer on 2025-06-01"),
        ("dle", "newbie left as a committer on 2025-06-20"),
    ]


async def test_what_the_file_carries_is_changed_in_the_file_until_the_flip(authenticated_client) -> None:
    """Read again from the file every day while it is of record, so a change made only here would be
    gone the next morning - and the daily round trip could never come out empty."""
    client = await authenticated_client("dle", roles="secretary")

    assert (await client.post("/api/roster/record/arbustum/pmc", json={"uid": "newbie"})).status_code == 409
    assert (await client.delete("/api/roster/record/arbustum/pmc/bt")).status_code == 409
    assert (await client.patch("/api/roster/record/arbustum", json={"site": "https://x.example/"})).status_code == 409


async def test_of_record_the_secretary_removes_a_member_on_a_day(authenticated_client, of_record) -> None:
    client = await authenticated_client("dle", roles="secretary")
    added = await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn", "joined": "2025-01-01"})
    assert added.status_code == 200

    removed = await client.delete("/api/roster/record/arbustum/pmc/jorn?left=2025-06-20")

    assert removed.status_code == 200
    assert (await removed.get_json())["pmc"][-1] == {"uid": "jorn", "joined": "2025-01-01", "left": "2025-06-20"}
    assert of_record == [File.CI_TXT, File.CI_TXT], "the file follows the record, once it is of record"


async def test_the_chair_stays_on_the_pmc_until_they_resign_the_chair(authenticated_client, of_record) -> None:
    """Off the PMC and still its chair, they would lose the project group and keep cn=pmc-chairs."""
    client = await authenticated_client("dle", roles="secretary")

    refused = await client.delete("/api/roster/record/arbustum/pmc/bt")

    assert refused.status_code == 409
    assert (await store.load()).bodies["arbustum"].members() == ["bt"]


async def test_a_chair_changes_their_own_body_and_a_member_does_not(authenticated_client, of_record) -> None:
    """bt chairs Arbustum and sits on it; jorn only sits on it. Chairing is what decides.

    jorn rather than an invented uid: somebody the roster does not know is refused at sign-in, before
    the rule this is about is ever asked, and the 403 would say nothing."""
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})).status_code == 200

    member = await authenticated_client("jorn")
    assert (await member.post("/api/roster/record/arbustum/pmc", json={"uid": "another"})).status_code == 403

    chair = await authenticated_client("bt")
    own = await chair.post("/api/roster/record/arbustum/pmc", json={"uid": "another"})
    other = await chair.post("/api/roster/record/boyau/pmc", json={"uid": "another"})

    assert own.status_code == 200
    assert (await own.get_json())["pmc"][-1] == {
        "uid": "another",
        "joined": datetime.datetime.now(datetime.UTC).date().isoformat(),
    }
    assert other.status_code == 403


async def test_a_chair_takes_nobody_off_the_pmc_and_a_member_may_go_themselves(authenticated_client, of_record) -> None:
    """Off the PMC, a member is taken by the Secretary or an admin, or goes of their own accord."""
    secretary = await authenticated_client("dle", roles="secretary")
    for uid in ("jorn", "kurt"):
        assert (await secretary.post("/api/roster/record/arbustum/pmc", json={"uid": uid})).status_code == 200

    chair = await authenticated_client("bt")
    refused = await chair.delete("/api/roster/record/arbustum/pmc/jorn")
    member = await authenticated_client("jorn")
    themselves = await member.delete("/api/roster/record/arbustum/pmc/jorn")
    somebody_else = await member.delete("/api/roster/record/arbustum/pmc/kurt")

    assert refused.status_code == 403
    assert themselves.status_code == 200
    assert somebody_else.status_code == 403
    assert (await store.load()).bodies["arbustum"].members() == ["bt", "kurt"]


@pytest.mark.parametrize(
    ("body_id", "uid", "held"),
    [("treasurer", "kurt", "holder"), ("concom", "liam", "chair"), ("arbustum", "bt", "chair")],
    ids=["an office", "a president's committee", "a pmc"],
)
async def test_an_officer_resigns_and_leaves_it_vacant(authenticated_client, of_record, body_id, uid, held) -> None:
    client = await authenticated_client(uid)

    resigned = await client.post(f"/api/roster/record/{body_id}/resign", json={})

    assert resigned.status_code == 200, await resigned.get_data(as_text=True)
    body = (await store.load()).bodies[body_id]
    assert getattr(body, held) == "notinavail"
    if body_id == "arbustum":
        assert body.members() == ["bt"], "a chair resigned keeps the PMC seat"
    assert "Vacant <notinavail@apache.org>" in (await files.rendered(await store.load()))[File.CI_TXT]


async def test_a_director_resigns_from_the_board_on_a_day(authenticated_client, of_record) -> None:
    from app.roster.record import BOARD

    client = await authenticated_client("ked")

    resigned = await client.post(f"/api/roster/record/{BOARD}/resign", json={"left": "2025-06-20"})

    assert resigned.status_code == 200
    board = (await store.load()).bodies[BOARD]
    assert board.members() == ["halldor", "jorn"]
    assert next(m for m in board.pmc if m.uid == "ked").left == "2025-06-20"
    assert "(ked)" not in (await files.rendered(await store.load()))[File.CI_TXT]


async def test_only_the_officer_or_the_secretary_resigns_for_them(authenticated_client, of_record) -> None:
    other = await authenticated_client("jorn")
    secretary = await authenticated_client("dle", roles="secretary")

    assert (await other.post("/api/roster/record/treasurer/resign", json={"uid": "kurt"})).status_code == 403
    assert (await secretary.post("/api/roster/record/treasurer/resign", json={"uid": "kurt"})).status_code == 200
    assert (await secretary.post("/api/roster/record/treasurer/resign", json={"uid": "kurt"})).status_code == 409, (
        "nothing left to resign from"
    )


async def test_the_president_appoints_the_chair_of_a_presidents_committee_and_no_other(
    authenticated_client, of_record
) -> None:
    president = await authenticated_client("jorn")
    director = await authenticated_client("ked")

    assert (await director.put("/api/roster/record/concom/chair", json={"uid": "kurt"})).status_code == 403
    appointed = await president.put("/api/roster/record/concom/chair", json={"uid": "kurt"})
    board_s = await president.put("/api/roster/record/arbustum/chair", json={"uid": "kurt"})

    assert appointed.status_code == 200
    assert (await store.load()).bodies["concom"].chair == "kurt"
    assert board_s.status_code == 409, "a PMC's chair is the board's to appoint"
    assert (await store.load()).bodies["arbustum"].chair == "bt"


@pytest.mark.parametrize(("body_id", "chair"), [("legal", "nozer"), ("concom", "liam")])
async def test_a_committees_chair_does_not_change_who_is_on_it(authenticated_client, of_record, body_id, chair) -> None:
    """committee-info.txt: a board committee changes by resolution and a President's committee by the
    President - not by its chair, as a PMC's does."""
    client = await authenticated_client(chair)

    assert (await client.post(f"/api/roster/record/{body_id}/pmc", json={"uid": "jorn"})).status_code == 403
    assert (await client.post(f"/api/roster/record/{body_id}/committers", json={"uid": "jorn"})).status_code == 403


async def test_a_board_committees_members_are_the_secretarys_to_add_and_their_own_to_leave(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """Legal Affairs, as its committee page asks it: the Secretary adds, its chair neither adds nor takes
    anybody off, a member goes themselves, and the chair stays until they resign the chair. Each is said
    as the committee's, not a PMC's.

    The record lists the chair of a board committee and nobody on it, so the chair is added too."""
    await _established(committee_info, "Legal Affairs", "2007-01")
    secretary = await authenticated_client("dle", roles="secretary")
    for uid in ("nozer", "jorn", "kurt"):
        assert (await secretary.post("/api/roster/record/legal/pmc", json={"uid": uid})).status_code == 200

    chair = await authenticated_client("nozer")
    chair_may = await (await chair.get("/api/roster/record/legal/may")).get_json()
    chair_adds = await chair.post("/api/roster/record/legal/pmc", json={"uid": "ked"})
    chair_removes = await chair.delete("/api/roster/record/legal/pmc/jorn")
    member = await authenticated_client("jorn")
    member_may = await (await member.get("/api/roster/record/legal/may")).get_json()
    somebody_else = await member.delete("/api/roster/record/legal/pmc/kurt")
    themselves = await member.delete("/api/roster/record/legal/pmc/jorn")
    the_chair = await secretary.delete("/api/roster/record/legal/pmc/nozer")

    assert chair_may["pmc"] == {"add": False, "remove": None}
    assert (chair_adds.status_code, chair_removes.status_code) == (403, 403)
    assert member_may["pmc"] == {"add": False, "remove": "self"}
    assert (somebody_else.status_code, themselves.status_code) == (403, 200)
    assert the_chair.status_code == 409, "the chair resigns the chair first"
    assert "then the committee left" in await the_chair.get_data(as_text=True)
    assert sorted((await store.load()).bodies["legal"].members()) == ["kurt", "nozer"]
    events = await (await secretary.get("/api/roster/record/legal/events")).get_json()
    said = [event["summary"] for event in events if event["source"] == "api"]
    assert re.fullmatch(r"jorn left as a committee member on \d{4}-\d{2}-\d{2}", said[0] or ""), said


async def _established(committee_info: CommitteeInfoCopy, name: str, month: str) -> None:
    """Give a committee the fixture lists with no establishment one, as an edit round the roster: section 3
    heads a committee's members with the month it was established."""
    committee_info.edit_round_the_roster(
        File.CI_YAML, f"    :name: {name}\n", f"    :name: {name}\n    :established: {month}\n"
    )
    await feed.reread()


async def test_of_record_a_presidents_committees_members_are_written_to_committee_info_and_read_back(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """Section 3 lists a board or President's committee's members as it lists a PMC's. Kept only in the
    record, a member would be dropped the next time an edit round the roster is read back."""
    await _established(committee_info, "Brand Management", "2009-04")
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/brand/pmc", json={"uid": "jorn"})).status_code == 200
    committee_info.edit_round_the_roster(File.CI_TXT, "* Boyau  (est.", "* Boyau   (est.")

    await feed.reread()

    written = committee_info.text(File.CI_TXT)
    assert re.search(r"\n\* Brand Management +\(est\. 04/2009\)\n +Jessica Orn +<jorn@", written), written
    assert (await store.load()).bodies["brand"].members() == ["jorn"]


async def test_of_record_a_committee_with_no_establishment_is_given_no_members(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """Section 3 heads a committee's members with the month it was established, and reads no heading
    without one: the members under it would be read as the committee's above. Legal Affairs has none in
    the fixture, so an add is refused rather than kept only in the record, to be lost at a read-back."""
    secretary = await authenticated_client("dle", roles="secretary")

    refused = await secretary.post("/api/roster/record/legal/pmc", json={"uid": "jorn"})

    assert refused.status_code == 409
    assert "established" in await refused.get_data(as_text=True)
    assert (await store.load()).bodies["legal"].members() == []
    assert "Legal Affairs" not in committee_info.text(File.CI_TXT).split("\n3. ")[1]


async def test_a_vacant_office_is_nobody_to_bat(authenticated_client, of_record) -> None:
    """Given the office's roles, the vacancy would be who the roster gives the Secretary's role - which BAT, asking
    the roster, mails as the Secretary. svetlana, the Assistant Secretary, still holds it."""
    from app.roster.record import VACANT

    client = await authenticated_client("dle", roles="secretary")
    assert (await client.post("/api/roster/record/secretary/resign", json={})).status_code == 200
    assert (await client.post("/api/roster/record/arbustum/resign", json={"uid": "bt"})).status_code == 200

    await roster_roles.refresh()

    assert roster_roles._READ.secretaries == {"svetlana"}
    vacancy = roster_roles.RosterSource().holding(VACANT)
    assert vacancy is None or not vacancy.roles


async def test_a_president_who_resigned_appoints_nobody(authenticated_client, of_record) -> None:
    """BAT's roster is reloaded when the commit reaches it; the record says at once."""
    president = await authenticated_client("jorn")
    assert (await president.post("/api/roster/record/president/resign", json={})).status_code == 200

    assert (await president.put("/api/roster/record/concom/chair", json={"uid": "kurt"})).status_code == 403


@pytest.mark.parametrize("uid", ["notinavail", "nobodyatall"])
async def test_the_president_appoints_somebody(authenticated_client, of_record, uid) -> None:
    """Not the vacancy, which is what resigning leaves, and not an account BAT does not know."""
    president = await authenticated_client("jorn")

    assert (await president.put("/api/roster/record/concom/chair", json={"uid": uid})).status_code == 400
    assert (await store.load()).bodies["concom"].chair == "liam"


async def test_who_may_be_appointed_is_asked_of_the_roles_the_web_layer_is_given(
    authenticated_client, of_record, directory_fake: DirectoryFake
) -> None:
    """As who may appoint is (`access.reader_or_abort`): kurt, the Treasurer, is nobody to appoint where those roles
    do not know him - the directory has no account for him. `test_the_president_appoints_the_chair_of_a_presidents_
    committee_and_no_other` is the control, appointing him with an account."""
    president = await authenticated_client("jorn")
    del directory_fake.people["kurt"]
    await roster_roles.refresh()

    appointed = await president.put("/api/roster/record/concom/chair", json={"uid": "kurt"})

    assert appointed.status_code == 400
    assert "'kurt' is nobody BAT knows" in await appointed.get_data(as_text=True)
    assert (await store.load()).bodies["concom"].chair == "liam"


@pytest.mark.parametrize(("uid", "status"), [("notinavail", 409), ("", 400)])
async def test_nobody_resigns_for_the_vacancy_or_for_an_empty_name(
    authenticated_client, of_record, uid, status
) -> None:
    """An empty name is not the caller: a form left blank would resign whoever sent it."""
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/treasurer/resign", json={})).status_code == 409, (
        "dle holds nothing"
    )
    assert (await secretary.post("/api/roster/record/treasurer/resign", json={"uid": "kurt"})).status_code == 200

    assert (await secretary.post("/api/roster/record/treasurer/resign", json={"uid": uid})).status_code == status


async def test_nothing_is_resigned_from_or_appointed_to_an_ended_body(authenticated_client, of_record) -> None:
    async with store.LOCK:
        roster = await store.load()
        changes.terminate_office(roster.bodies, office="w3crelations", on="2025-06-18")
        roster.bodies["concom"].retired = "2025-06-18"
        await store.save(
            roster, [store.Change("w3crelations", "ended"), store.Change("concom", "ended")], store.Provenance("feed")
        )
    holder = (await store.load()).bodies["w3crelations"].holder
    officer = await authenticated_client(holder or "eberzins")
    president = await authenticated_client("jorn")

    assert (await officer.post("/api/roster/record/w3crelations/resign", json={})).status_code == 409
    assert (await president.put("/api/roster/record/concom/chair", json={"uid": "kurt"})).status_code == 409


async def test_who_holds_a_position_is_changed_in_the_files_only_once_of_record(authenticated_client) -> None:
    client = await authenticated_client("kurt")
    president = await authenticated_client("jorn")

    assert (await client.post("/api/roster/record/treasurer/resign", json={})).status_code == 409
    assert (await president.put("/api/roster/record/concom/chair", json={"uid": "kurt"})).status_code == 409


async def test_who_is_in_a_body_and_every_other_officer_are_read(authenticated_client) -> None:
    """Current ones only - not a committer who left, not an office that ended - and a vacancy is nobody,
    not the uid it is written with."""
    from app.roster.record import VACANT

    client = await authenticated_client("dle", roles="secretary")
    for uid in ("coder", "gone"):
        assert (await client.post("/api/roster/record/arbustum/committers", json={"uid": uid})).status_code == 200
    assert (await client.delete("/api/roster/record/arbustum/committers/gone")).status_code == 200
    async with store.LOCK:
        roster = await store.load()
        changes.terminate_office(roster.bodies, office="w3crelations", on="2025-06-18")
        roster.bodies["treasurer"].holder = VACANT
        await store.save(
            roster,
            [store.Change("w3crelations", "ended"), store.Change("treasurer", "vacant")],
            store.Provenance("feed"),
        )

    people = await (await client.get("/api/roster/record/arbustum/people")).get_json()
    officers = await (await client.get("/api/roster/officers")).get_json()

    assert (people["chair"], people["pmc"], people["committers"]) == ("bt", ["bt"], ["coder"])
    assert (await (await client.get("/api/roster/record/boyau/people")).get_json())["committers"] is None
    by_id = {officer["id"]: officer["uid"] for officer in officers}
    assert (by_id["treasurer"], by_id["concom"]) == (None, "liam")
    assert "w3crelations" not in by_id, "an office that ended"
    assert "arbustum" not in by_id, "a PMC's chair is on its own people"


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("post", "/api/roster/record/arbustum/pmc", {"uid": "Not A Uid"}),
        ("post", "/api/roster/record/arbustum/pmc", {"uid": "newbie", "joined": "2026-13-45"}),
        ("post", "/api/roster/record/arbustum/pmc", {"uid": "newbie", "joined": "9999-01-01"}),
        ("delete", "/api/roster/record/arbustum/pmc/bt?left=1999-12-31", None),
    ],
)
async def test_what_the_record_cannot_hold_is_refused(authenticated_client, of_record, method, path, body) -> None:
    """Not a uid, and a day that is not one, or has not happened, or comes before the joining it ends."""
    client = await authenticated_client("dle", roles="secretary")

    response = await getattr(client, method)(path, **({"json": body} if body is not None else {}))

    assert response.status_code == 400, await response.get_data(as_text=True)
    assert of_record == [], "nothing was committed for a write that was refused"


async def test_a_bodys_details_are_changed_logged_and_placed(authenticated_client, of_record) -> None:
    client = await authenticated_client("dle", roles="secretary")

    changed = await client.patch("/api/roster/record/boyau", json={"site": "https://boyau.apache.org/about/"})

    document = await changed.get_json()
    assert document["site"] == "https://boyau.apache.org/about/"
    assert "https://boyau.apache.org/about/" in (await files.rendered(await store.load()))[File.CI_YAML]


async def test_a_write_whose_commit_failed_changes_nothing(authenticated_client, of_record, monkeypatch) -> None:
    """The files are where an edit made round the roster is read back from, so a change saved without
    them would be taken back by the next write. Nothing is saved, and repeating the write makes it."""
    client = await authenticated_client("dle", roles="secretary")
    files_of = working_copy.get()
    working = files_of.commit

    async def refuse(*_args) -> None:
        raise ConnectionError("svn went away")

    monkeypatch.setattr(files_of, "commit", refuse)
    first = await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})

    assert first.status_code == 503
    assert (await store.load()).bodies["arbustum"].members() == ["bt"], "nothing was saved"
    assert not [e for e in await roster_service.get_roster_events("arbustum") if e.source == "api"]

    monkeypatch.setattr(files_of, "commit", working)
    again = await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})

    assert again.status_code == 200
    assert of_record == [File.CI_TXT]
    assert (await store.load()).bodies["arbustum"].members() == ["bt", "jorn"]


_ARBUSTUM_PMC: Final[str] = "    Brian Torphic              <bt@example.org>                 [2001-01-01]\n"


async def test_of_record_an_edit_made_round_the_roster_is_kept(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """Whimsy and a person with svn may still change committee-info. The next write reads their edit
    back in rather than committing a rendering that would revert it."""
    client = await authenticated_client("dle", roles="secretary")
    assert (await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})).status_code == 200
    committee_info.edit_round_the_roster(
        File.CI_TXT,
        _ARBUSTUM_PMC,
        _ARBUSTUM_PMC + "    Svetlana Platanić          <svetlana@example.org>           [2025-06-01]\n",
    )

    added = await client.post("/api/roster/record/boyau/pmc", json={"uid": "dle"})

    assert added.status_code == 200
    assert sorted((await store.load()).bodies["arbustum"].members()) == ["bt", "jorn", "svetlana"]
    assert "<svetlana@example.org>" in committee_info.text(File.CI_TXT), "the edit is still in the file"
    events = [e.summary for e in await roster_service.get_roster_events("arbustum") if e.source == "seed"]
    assert events[-1] == "read from committee-info.txt and committee-info.yaml", "and logged as read back"


async def test_of_record_the_files_are_read_back_only_when_changed_round_the_roster(
    authenticated_client, committee_info: CommitteeInfoCopy, monkeypatch
) -> None:
    """The roster's own commits are not read back: every body read again from the files would be work
    for nothing on every write, and every svn commit BAT hears."""
    from app.roster import feed

    client = await authenticated_client("dle", roles="secretary")
    assert (await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})).status_code == 200
    read_back: list[str] = []
    seed = store.seed

    async def spy(*args, **kwargs) -> store.Roster:
        read_back.append("read back")
        return await seed(*args, **kwargs)

    monkeypatch.setattr(store, "seed", spy)

    await feed.reread()
    assert read_back == []

    committee_info.edit_round_the_roster(File.CI_TXT, "(est. 01/2002)", "(est. 01/2002) ")
    await feed.reread()
    assert read_back == ["read back"], "and an edit made round it is"


_SVETLANA: Final[str] = "    Svetlana Platanić          <svetlana@example.org>           [2025-06-01]\n"


def _svetlana_joins_arbustum_round_the_roster(committee_info: CommitteeInfoCopy) -> None:
    committee_info.edit_round_the_roster(File.CI_TXT, _ARBUSTUM_PMC, _ARBUSTUM_PMC + _SVETLANA)


async def test_of_record_the_apply_asks_a_trial_that_has_read_back_an_edit_made_round_the_roster(
    running_app, committee_info: CommitteeInfoCopy
) -> None:
    """The apply asks at head, as a write of the roster's own reads: an edit made round the roster is read
    back in before the apply asks who is on a PMC. The checklist and the preview ask the record as it
    stands, and read nothing back. What BAT's apply asks, the roster answers (`app.roster.trial.holdings`)."""
    _svetlana_joins_arbustum_round_the_roster(committee_info)
    async with running_app.app_context():
        as_it_stands = await roster_trial.holdings()
        at_head = await roster_trial.holdings(at_head=True)

    assert isinstance(as_it_stands, roster_trial.Trial) and isinstance(at_head, roster_trial.Trial)
    assert "svetlana" not in [uid for uid, _name in as_it_stands.pmc_members("Arbustum")], "read back by a preview"
    assert "svetlana" in [uid for uid, _name in at_head.pmc_members("Arbustum")]


async def test_of_record_reading_back_keeps_the_days_the_files_say_only_the_month_of(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """The record dates an establishment to the day and the file to the month, and the file names one
    previous name with no date. Read back after every edit made round the roster, the record would lose
    them one by one."""
    from app.roster import feed
    from app.roster.record import Former

    async with store.LOCK:
        roster = await store.load()
        arbustum = roster.bodies["arbustum"]
        assert arbustum.established == "2002-01", "the fixture's Arbustum moved"
        arbustum.established = "2002-01-15"
        arbustum.former = [
            Former(id="shrubbery", name="Shrubbery", until="2019-02-20"),
            Former(id="treeish", name="Treeish", until="2024-05-15"),
        ]
        await store.save(roster, [store.Change("arbustum", "dated to the day")], store.Provenance("api", by="dle"))
    _svetlana_joins_arbustum_round_the_roster(committee_info)

    await feed.reread()

    arbustum = (await store.load()).bodies["arbustum"]
    assert "svetlana" in arbustum.members(), "the edit was read back"
    assert arbustum.established == "2002-01-15"
    assert arbustum.former == [
        Former(id="shrubbery", name="Shrubbery", until="2019-02-20"),
        Former(id="treeish", name="Treeish", until="2024-05-15"),
    ]


@pytest.mark.parametrize("ended", ["an office", "a PMC"])
async def test_of_record_reading_back_keeps_an_ended_body_whole(
    committee_info: CommitteeInfoCopy, running_app, ended: str
) -> None:
    """The files stop listing an ended body, or keep a yaml remnant of it that reads as a committee,
    current and empty. The record's is the whole of what is known about it."""
    from app.roster import feed

    body_id = "w3crelations" if ended == "an office" else "boyau"
    async with running_app.app_context(), store.LOCK:
        async with files.for_update() as roster:
            if ended == "an office":
                changes.terminate_office(roster.bodies, office=body_id, on="2025-06-18")
            else:
                changes.terminate(roster.bodies, project=body_id, on="2025-06-18")
            before = roster.bodies[body_id].model_copy(deep=True)
            await files.save(roster, [store.Change(body_id, "ended")], store.Provenance("feed"))
    _svetlana_joins_arbustum_round_the_roster(committee_info)

    await feed.reread()

    after = await store.load()
    assert "svetlana" in after.bodies["arbustum"].members(), "the edit was read back"
    assert after.bodies[body_id] == before


async def test_of_record_a_rename_made_round_the_roster_keeps_the_committers(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """The files never carry committers. Matched only by id, a body renamed by hand would be read back
    with none, and every one of them said to have left - which the directory carries into LDAP."""
    from app.roster import feed

    client = await authenticated_client("dle", roles="secretary")
    assert (await client.post("/api/roster/record/arbustum/committers", json={"uid": "coder"})).status_code == 200
    committee_info.edit_round_the_roster(File.CI_TXT, "    Arbustum ", "    Treeish  ")
    committee_info.edit_round_the_roster(File.CI_TXT, "* Arbustum  (est.", "* Treeish  (est.")
    committee_info.edit_round_the_roster(
        File.CI_YAML,
        "  arbustum:\n    :name: Arbustum\n",
        "  treeish:\n    :name: Treeish\n    :previous_name: Arbustum\n",
    )
    before = len(await roster_service.get_roster_changes())

    await feed.reread()

    treeish = (await store.load()).bodies["treeish"]
    assert [m.uid for m in treeish.committers or []] == ["coder"]
    logged = [(c.change, c.uid) for c in (await roster_service.get_roster_changes())[before:]]
    assert ("committer-left", "coder") not in logged
    assert ("renamed", None) in logged


async def test_a_seat_the_board_fills_reaches_the_log_with_no_board_in_the_record(roster) -> None:
    """committee-info.txt without its directors table has no board in the record, and the directory
    still has to seat the director in cn=board."""
    from app.actions.board_record_client import DIRECTOR_SEATS
    from app.roster.record import BOARD

    del roster.bodies[BOARD]
    await store.save(roster, [], store.Provenance("seed"), removed=[BOARD])
    document = _document(appointments=[{"office": DIRECTOR_SEATS, "person": "jane", "verb": "appointed"}])

    publication = board_record_client.Publication(
        agenda_id=MEETING, sequence=1, published_at=datetime.datetime.fromisoformat(f"{MEETING}T21:30:00Z")
    )
    state, detail = await feed._apply(publication, document)

    assert state == ConsumptionState.APPLIED
    assert detail == "refused: the roster has no board to record jane as appointed on"
    assert [(c.body_id, c.change, c.uid) for c in await roster_service.get_roster_changes()][-1:] == [
        ("board", "joined", "jane")
    ]


async def test_of_record_the_reporter_import_reads_back_first(
    authenticated_client, committee_info: CommitteeInfoCopy, monkeypatch
) -> None:
    """A writer like any other: it commits the whole rendering, which would take the edit back."""
    client = await authenticated_client("halldor", roles="admin")

    async def fetched() -> tuple[dict[str, Any], dict[str, Any]]:
        return {"arbustum": {"newbie": ["New", 0]}}, {}

    monkeypatch.setattr(reporter, "fetch", fetched)
    _svetlana_joins_arbustum_round_the_roster(committee_info)

    assert (await client.post("/api/roster/import-reporter")).status_code == 200

    assert _SVETLANA in committee_info.text(File.CI_TXT)
    assert "svetlana" in (await store.load()).bodies["arbustum"].members()


async def test_a_save_that_fails_after_the_commit_says_so(authenticated_client, of_record, monkeypatch) -> None:
    """The file has the change, and the record reads it back at the next write: "nothing was changed"
    would be false."""
    client = await authenticated_client("dle", roles="secretary")

    async def broken(*_args, **_kwargs) -> None:
        raise ConnectionError("the database went away")

    monkeypatch.setattr(store, "save_committed", broken)
    response = await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})

    assert response.status_code == 500
    assert "was committed" in await response.get_data(as_text=True)
    assert of_record == [File.CI_TXT], "the commit landed"


async def test_files_the_reader_refuses_hold_up_no_reload_and_refuse_a_write(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """An edit round the roster that cannot be read stops nothing but the roster: BAT still loads its
    committees, as the record has them, and a write says why it cannot be made."""
    from app.roster import feed

    client = await authenticated_client("dle", roles="secretary")
    arbustum_row = "    Arbustum                Brian Torphic <bt@example.org>\n"
    committee_info.edit_round_the_roster(File.CI_TXT, arbustum_row, arbustum_row + arbustum_row)

    await feed.read_back()
    response = await client.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})

    assert response.status_code == 409, await response.get_data(as_text=True)
    assert "cannot be read" in await response.get_data(as_text=True)


def _board(*memberships: Membership) -> Body:
    return Body(id="board", kind=Kind.BOARD, name="Board of Directors", pmc=list(memberships))


def test_reading_back_keeps_a_directors_earlier_term_and_the_day_they_were_seated() -> None:
    """The directors table has no dates. A director who left and was seated again is listed undated,
    which is a term of its own and not the one that ended; and one the feed seated keeps the day."""
    record = store.Roster(
        bodies={"board": _board(Membership(uid="x", left="2025-03-19"), Membership(uid="new", joined="2026-06-17"))},
        layout=None,
    )
    files_say = {"board": _board(Membership(uid="x"), Membership(uid="new"))}

    store._carry_over(record, files_say)

    assert files_say["board"].pmc == [
        Membership(uid="x"),
        Membership(uid="new", joined="2026-06-17"),
        Membership(uid="x", left="2025-03-19"),
    ]


def test_a_board_the_files_no_longer_list_is_refused_not_ended() -> None:
    """A heading mistyped or the table cut by hand: read as written, the board would go, history and all."""
    from app.roster.committee_info import ReadingError

    record = store.Roster(bodies={"board": _board(Membership(uid="x"))}, layout=None)

    with pytest.raises(ReadingError):
        store._no_board_lost(record, {})


def test_a_body_is_unchanged_whichever_schema_version_wrote_it() -> None:
    """Else the first read back after 1.1 would log every body as read from the files."""
    from app.roster.record import Schema

    stored = Body(id="x", kind=Kind.PMC, name="X", chair="bt")
    stored.schema_ = Schema(major=1, minor=0)

    assert store._unchanged(stored, Body(id="x", kind=Kind.PMC, name="X", chair="bt"))
    assert not store._unchanged(stored, Body(id="x", kind=Kind.PMC, name="X", chair="zulalila"))


async def test_of_record_a_directors_table_cut_round_the_roster_is_refused(
    committee_info: CommitteeInfoCopy,
) -> None:
    from app.roster import feed
    from app.roster.committee_info import ReadingError
    from app.roster.record import BOARD

    text = committee_info.text(File.CI_TXT)
    table = text[text.index("The ASF also has the following Directors:") : text.index("Note that per the bylaws")]
    committee_info.edit_round_the_roster(File.CI_TXT, table, "")

    with pytest.raises(ReadingError):
        await feed.reread()

    assert (await store.load()).bodies[BOARD].members() == ["halldor", "ked", "jorn"]


async def test_the_first_read_back_after_a_schema_bump_logs_nothing(running_app) -> None:
    """Every stored document says the minor it was written at; a fresh reading says today's."""
    from app.roster.record import Schema

    async with running_app.app_context():
        async with store.LOCK:
            roster = await feed.ensure_seeded()
            for body in roster.bodies.values():
                body.schema_ = Schema(major=1, minor=0)
            written = [store.Change(body_id, "written at 1.0") for body_id in roster.bodies]
            await store.save(roster, written, store.Provenance("seed"))
        before = len(await roster_service.get_roster_events())

        await feed.reread()

        assert len(await roster_service.get_roster_events()) == before


async def test_a_director_change_the_record_refuses_holds_nothing_back(roster) -> None:
    """Refused however often it is tried - a resignation dated before the seat it ends, a seat with no
    board to record it on - so it is said on the run, and the catch-up goes on."""
    from app.actions.board_record_client import DIRECTOR_SEATS
    from app.roster.record import BOARD

    changes.add_pmc_member(roster.bodies[BOARD], "newdirector", "2026-06-17")
    _, _, refused = feed.apply_document(
        roster, _document(appointments=[{"office": DIRECTOR_SEATS, "person": "newdirector", "verb": "resigned"}])
    )
    assert refused == [f"newdirector cannot have left on {MEETING}, before joining on 2026-06-17"]

    del roster.bodies[BOARD]
    _, _, refused = feed.apply_document(
        roster, _document(appointments=[{"office": DIRECTOR_SEATS, "person": "jane", "verb": "appointed"}])
    )
    assert refused == ["the roster has no board to record jane as appointed on"]


# --- reporter's history -------------------------------------------------------------------------


def test_reporters_epoch_is_read_in_utc_and_its_zero_is_said(monkeypatch) -> None:
    # somewhere 23:30 UTC is already tomorrow, or a local-time reading would pass here too
    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    try:
        late_on_new_years_day = int(datetime.datetime(2020, 1, 1, 23, 30, tzinfo=datetime.UTC).timestamp())

        assert reporter.joined_on(late_on_new_years_day) == "2020-01-01"
        assert reporter.joined_on(0) == "before-tracking"
    finally:
        monkeypatch.undo()
        time.tzset()


async def test_reporters_history_fills_in_and_overwrites_nothing(roster) -> None:
    changes.add_committer(roster.bodies["boyau"], "already", "2024-01-01")
    epoch = int(datetime.datetime(2019, 5, 1, tzinfo=datetime.UTC).timestamp())

    imported = reporter.import_history(
        roster,
        committers={
            "arbustum": {"bt": ["Brian Torphic", 0], "newbie": ["New", epoch]},
            "boyau": {"x": ["X", epoch]},
            "gone": {},
        },
        pmc={"arbustum": {"bt": ["Brian Torphic", epoch], "stranger": ["S", epoch]}},
    )

    assert roster.bodies["arbustum"].committers == [
        Membership(uid="bt", joined="before-tracking"),
        Membership(uid="newbie", joined="2019-05-01"),
    ]
    assert [m.uid for m in roster.bodies["boyau"].committers or []] == ["already"], "tracked already, so untouched"
    assert roster.bodies["arbustum"].pmc[0].joined == "2001-01-01", "the file's date stands"
    assert imported.pmc_members_not_in_the_file == 1
    assert imported.unknown_committees == ["gone"]


# --- against the files, and the flip ------------------------------------------------------------


async def test_both_files_are_committed_in_one_revision(roster, monkeypatch) -> None:
    """The txt landing without the yaml leaves a body the yaml never gets: the next write reads the txt
    back, finds nothing left to change, and commits nothing. One svnmucc commit, against the older of
    the two revisions, which refuses whatever either would - as the roster commits to its working copy."""
    from app import svn
    from app.data_source import SvnDataSource

    puts: list[tuple[list[str], str | None]] = []

    async def put_many(paths, _username, _message, options) -> None:
        puts.append(([url for _path, url in paths], options.revision))

    async def update(_self) -> None:
        return None

    revisions = {"committee-info.txt": "12", "committee-info.yaml": "9"}
    monkeypatch.setattr(svn, "put_many", put_many)
    monkeypatch.setattr(SvnDataSource, "update", update)
    monkeypatch.setattr(
        SvnDataSource,
        "svn_info",
        property(
            lambda self: SimpleNamespace(
                url=f"https://svn.example/{self.path.name}", revision=revisions[self.path.name]
            )
        ),
    )

    await working_copy.get().commit({File.CI_TXT: "txt", File.CI_YAML: "yaml"}, "a message")

    assert puts == [(["https://svn.example/committee-info.txt", "https://svn.example/committee-info.yaml"], "9")]


async def test_the_files_follow_the_record_only_once_it_is_of_record(roster, monkeypatch) -> None:
    changes.change_chair(roster.bodies, project="boyau", chair="bt")
    committed: list[File] = []

    async def commit(contents, _message) -> None:
        committed.extend(contents)

    monkeypatch.setattr(working_copy.get(), "commit", commit)

    assert list(await files.differences(roster)) == ["CI_TXT"], "a chair is in the text file and not the yaml"
    assert await files.sync(roster, "a message") == [], "the files are of record: nothing is committed"

    monkeypatch.setattr(config.get().roster, "of_record", True)
    assert await files.sync(roster, "a message") == ["CI_TXT"]
    assert committed == [File.CI_TXT]


# --- the round trip, the daily re-read, and failures ---------------------------------------------


async def test_todays_files_are_round_tripped_and_what_the_record_lacks_is_named(running_app) -> None:
    from app import tasks

    async with running_app.app_context():
        await tasks.check_roster_against_the_files()

        drift = files.last_drift()
        assert drift is not None, "the daily task did not round-trip the files"
        assert drift.differences == {}
        assert drift.gaps == [], "a yaml name of its own - Security beside Security Team - is carried"


async def test_a_reread_keeps_what_only_the_record_holds(running_app) -> None:
    """The committers the file never carries, and a membership that ended on a day - which the file
    forgets the moment it ends, and a fresh reading would lose."""
    async with running_app.app_context():
        async with store.LOCK:
            roster = await feed.ensure_seeded()
            changes.add_committer(roster.bodies["arbustum"], "newbie", "2025-06-01")
            roster.bodies["arbustum"].pmc.append(Membership(uid="gone", joined="2010-01-01", left="2020-01-01"))
            await store.save(roster, [store.Change("arbustum", "test")], store.Provenance("api"))

        reread = await feed.reread()

        arbustum = reread.bodies["arbustum"]
        assert arbustum.committers == [Membership(uid="newbie", joined="2025-06-01")]
        assert Membership(uid="gone", joined="2010-01-01", left="2020-01-01") in arbustum.pmc
        assert arbustum.members() == ["bt"], "and what the file says of the PMC now is read afresh"


def _publish_a_chair_change(fake: BoardRecordsFake, meeting: str, chair: str) -> None:
    _published(
        fake,
        meeting,
        {
            "title": "Change the Apache Arbustum Project Chair",
            "anchor": "section-7A",
            "outcome": "approved",
            "actions": [{"verb": "chair", "project": "arbustum", "name": "Arbustum", "chair": chair}],
        },
    )


async def test_a_publication_that_fails_holds_back_every_later_one(
    running_app, board_records_fake, monkeypatch
) -> None:
    """June's chair change fails once. Applied past it, July's chair would be the one June's retry
    then overwrote; held back, the two go through in the order the board decided them."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        _publish_a_chair_change(board_records_fake, "2025-06-18", "zulalila")
        _publish_a_chair_change(board_records_fake, "2025-07-16", "newchair")
        laid_over = feed.apply_document

        def refuse_june(roster, document, **kwargs):
            if document["meeting"] == "2025-06-18":
                raise RuntimeError("the store went away")
            return laid_over(roster, document, **kwargs)

        monkeypatch.setattr(feed, "apply_document", refuse_june)
        await feed.catch_up()

        consumed = {c.agenda_id: (c.state, c.detail) for c in await roster_service.get_feed_consumptions("roster")}
        assert consumed == {"2025-06-18": (ConsumptionState.FAILED, "RuntimeError: the store went away")}

        monkeypatch.setattr(feed, "apply_document", laid_over)
        await feed.catch_up()

        consumed = {c.agenda_id: c.state for c in await roster_service.get_feed_consumptions("roster")}
        assert consumed == {"2025-06-18": ConsumptionState.APPLIED, "2025-07-16": ConsumptionState.APPLIED}
        assert (await store.load()).bodies["arbustum"].chair == "newchair", "the board's last word"


async def test_a_change_the_record_refuses_holds_nothing_back(running_app, board_records_fake) -> None:
    """A refusal is a property of the record - June renaming Boyau onto Arbustum's id is refused
    however often it is tried - so it is said on the run and the catch-up goes on. Held back on it,
    every later meeting would wait for good, and of record never reach committee-info.txt."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        _published(
            board_records_fake,
            "2025-06-18",
            {
                "title": "Rename the Apache Boyau Project",
                "anchor": "section-7A",
                "outcome": "approved",
                "actions": [
                    {
                        "verb": "rename",
                        "project": "arbustum",
                        "name": "Arbustum",
                        "previous": "boyau",
                        "previous_name": "Boyau",
                    }
                ],
            },
        )
        _publish_a_chair_change(board_records_fake, "2025-07-16", "newchair")

        await feed.catch_up()

        consumed = {c.agenda_id: (c.state, c.detail) for c in await roster_service.get_feed_consumptions("roster")}
        assert consumed["2025-06-18"] == (
            ConsumptionState.APPLIED,
            "refused: arbustum is already another body's id; boyau cannot be renamed onto it",
        )
        assert consumed["2025-07-16"] == (ConsumptionState.APPLIED, None)
        assert (await store.load()).bodies["arbustum"].chair == "newchair"


async def test_of_record_a_commit_that_failed_is_made_by_the_next_catch_up(
    running_app, of_record, board_records_fake, monkeypatch
) -> None:
    """Nothing is saved while the commit fails, so the publication fails with it and is applied again,
    commit and all, at the next catch-up."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        _publish_a_chair_change(board_records_fake, "2025-06-18", "zulalila")
        files_of = working_copy.get()
        working = files_of.commit

        async def refuse(*_args) -> None:
            raise ConnectionError("svn went away")

        monkeypatch.setattr(files_of, "commit", refuse)
        await feed.catch_up()
        assert of_record == []
        assert (await store.load()).bodies["arbustum"].chair == "bt", "nothing saved without the commit"
        assert not [e for e in await roster_service.get_roster_events("arbustum") if e.source == "feed"]
        runs = {c.agenda_id: c.state for c in await roster_service.get_feed_consumptions("roster")}
        assert runs["2025-06-18"] == ConsumptionState.FAILED

        monkeypatch.setattr(files_of, "commit", working)
        await feed.catch_up()

        assert of_record == [File.CI_TXT], "the chair change never reached committee-info.txt"
        assert (await store.load()).bodies["arbustum"].chair == "zulalila"


async def test_the_files_are_not_read_back_whole_once_the_record_is_of_record(
    authenticated_client, monkeypatch
) -> None:
    """As BAT's admin page asks it to (`POST /api/roster/reseed`)."""
    client = await authenticated_client("halldor", roles="admin")

    assert (await client.post("/api/roster/reseed")).status_code == 200
    monkeypatch.setattr(config.get().roster, "of_record", True)
    assert (await client.post("/api/roster/reseed")).status_code == 409


async def test_reporters_history_is_imported_through_admin(authenticated_client, monkeypatch) -> None:
    """As BAT's admin page asks it to (`POST /api/roster/import-reporter`)."""
    client = await authenticated_client("halldor", roles="admin")

    async def fetched() -> tuple[dict[str, Any], dict[str, Any]]:
        return {"arbustum": {"newbie": ["New", 0]}}, {}

    monkeypatch.setattr(reporter, "fetch", fetched)
    response = await client.post("/api/roster/import-reporter")

    assert response.status_code == 200, await response.get_data(as_text=True)
    assert (await store.load()).bodies["arbustum"].committers == [Membership(uid="newbie", joined="before-tracking")]
    [event] = [e for e in await roster_service.get_roster_events("arbustum") if e.source == "import"]
    assert event.by == "halldor"


# --- what a page may offer --------------------------------------------------------------------------


async def test_before_the_flip_a_chair_may_change_committers_and_nothing_the_file_carries(authenticated_client) -> None:
    chair = await authenticated_client("bt")
    member = await authenticated_client("jorn")

    mine = await (await chair.get("/api/roster/record/arbustum/may")).get_json()
    theirs = await (await member.get("/api/roster/record/arbustum/may")).get_json()

    assert mine == {
        "uid": "bt",
        "of_record": False,
        "committers": {"add": True, "remove": "any"},
        "invite": True,
        "pmc": {"add": False, "remove": None},
        "details": False,
        "resign": False,
        "appoint_chair": False,
        "record_resignation": None,
        "private_list": None,
    }
    assert theirs["committers"] == {"add": False, "remove": None}


async def test_may_names_the_private_list_the_votes_are_held_on(authenticated_client) -> None:
    """The list the notices go to, from the body's site, or for a committee without one of its own, the
    address the Foundation runs it at; null where neither says."""
    reader = await authenticated_client("jorn")

    async def private_list(body_id: str) -> str | None:
        return (await (await reader.get(f"/api/roster/record/{body_id}/may")).get_json())["private_list"]

    assert await private_list("boyau") == "private@boyau.apache.org"
    assert await private_list("concom") == "planners@apachecon.org"
    assert await private_list("arbustum") is None
    assert await private_list("treasurer") is None


async def test_may_names_a_committees_own_list_and_not_one_after_its_site(authenticated_client) -> None:
    """Only a PMC's list is named after its site: tac's site is tac.apache.org, and its list tac@apache.org."""
    reader = await authenticated_client("jorn")

    async def private_list(body_id: str) -> str | None:
        return (await (await reader.get(f"/api/roster/record/{body_id}/may")).get_json())["private_list"]

    assert await private_list("tac") == "tac@apache.org"
    assert await private_list("fundraising") == "fundraising-private@apache.org", "not private@www.apache.org"


async def test_of_record_each_reader_is_offered_what_the_write_would_take(authenticated_client, of_record) -> None:
    """The same rules the writes ask: the Secretary takes anybody off, a member only goes themselves,
    the chair adds and takes nobody off and may resign the chair."""
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/arbustum/pmc", json={"uid": "jorn"})).status_code == 200
    chair = await authenticated_client("bt")
    member = await authenticated_client("jorn")

    offered = {
        uid: await (await client.get("/api/roster/record/arbustum/may")).get_json()
        for uid, client in (("dle", secretary), ("bt", chair), ("jorn", member))
    }

    assert {uid: (may["pmc"], may["resign"]) for uid, may in offered.items()} == {
        "dle": ({"add": True, "remove": "any"}, False),
        "bt": ({"add": True, "remove": None}, True),
        "jorn": ({"add": False, "remove": "self"}, False),
    }
    # `any` is anybody but the chair, whom the write keeps until they resign the chair - the page leaves
    # their row without a Remove - and `self` is the member's own departure
    assert (await secretary.delete("/api/roster/record/arbustum/pmc/bt")).status_code == 409
    assert (await member.delete("/api/roster/record/arbustum/pmc/jorn")).status_code == 200


# --- a body's history -------------------------------------------------------------------------------


async def test_a_bodys_history_says_what_changed_and_on_what_authority(authenticated_client) -> None:
    """Newest first: a change through the API with who made it, a board decision with its meeting, and
    the reading of the files the roster began from - under the id the body had then, since a renamed
    body keeps the history it had before."""
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.get("/api/roster/record/boyau")).status_code == 200, "the first read seeds the roster"
    # held only around this save: an API write takes the same lock
    async with store.LOCK:
        roster = await store.load()
        changes.rename(roster.bodies, previous="boyau", project="causeway", name="Causeway", on=MEETING)
        await store.save(
            roster,
            [store.Change("causeway", "renamed from Boyau")],
            store.Provenance("feed", publication=f"{MEETING}/1"),
            removed=["boyau"],
        )
    added = await secretary.post("/api/roster/record/causeway/committers", json={"uid": "jorn", "joined": "2025-06-20"})
    assert added.status_code == 200

    events = await (await secretary.get("/api/roster/record/causeway/events")).get_json()

    assert [(e["source"], e["by"], e["meeting"], e["summary"]) for e in events] == [
        ("api", "dle", None, "jorn joined as a committer on 2025-06-20"),
        ("feed", None, MEETING, "renamed from Boyau"),
        ("seed", None, None, "read from committee-info.txt and committee-info.yaml"),
    ]
    assert (await secretary.get("/api/roster/record/nonesuch/events")).status_code == 404


async def test_a_body_renamed_back_to_an_earlier_id_lists_each_event_once(authenticated_client) -> None:
    """Boyau to Causeway and back: what was written under boyau before the first rename is read once,
    and what was written under causeway while it was the body's is read too."""
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.get("/api/roster/record/boyau")).status_code == 200, "the first read seeds the roster"
    for previous, project, name, publication in (
        ("boyau", "causeway", "Causeway", 1),
        ("causeway", "boyau", "Boyau", 2),
    ):
        async with store.LOCK:
            roster = await store.load()
            changes.rename(roster.bodies, previous=previous, project=project, name=name, on=MEETING)
            await store.save(
                roster,
                [store.Change(project, f"renamed from {previous}")],
                store.Provenance("feed", publication=f"{MEETING}/{publication}"),
                removed=[previous],
            )

    events = await (await secretary.get("/api/roster/record/boyau/events")).get_json()

    assert [e["summary"] for e in events] == [
        "renamed from causeway",
        "renamed from boyau",
        "read from committee-info.txt and committee-info.yaml",
    ]


async def test_an_id_a_renamed_body_left_and_another_took_brings_none_of_its_history(authenticated_client) -> None:
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.get("/api/roster/record/boyau")).status_code == 200, "the first read seeds the roster"
    async with store.LOCK:
        roster = await store.load()
        changes.rename(roster.bodies, previous="boyau", project="causeway", name="Causeway", on=MEETING)
        await store.save(
            roster,
            [store.Change("causeway", "renamed from Boyau")],
            store.Provenance("feed", publication=f"{MEETING}/1"),
            removed=["boyau"],
        )
        roster.bodies["boyau"] = Body(id="boyau", kind=Kind.PMC, name="Boyau", established=MEETING)
        await store.save(roster, [store.Change("boyau", "a different body, established anew")], store.Provenance("api"))
        # and the renamed body goes on changing: its first event under the new id is still where it begins
        await store.save(roster, [store.Change("causeway", "a later change")], store.Provenance("api"))

    events = await (await secretary.get("/api/roster/record/causeway/events")).get_json()

    assert [e["summary"] for e in events] == [
        "a later change",
        "renamed from Boyau",
        "read from committee-info.txt and committee-info.yaml",
    ]


async def test_of_record_the_secretary_is_offered_recording_somebody_elses_resignation(
    authenticated_client, of_record
) -> None:
    """From their letter: the chair or the holder, and only while there is one who is not the reader."""
    secretary = await authenticated_client("dle", roles="secretary")
    chair = await authenticated_client("bt")

    async def offered(client, body_id: str) -> str | None:
        return (await (await client.get(f"/api/roster/record/{body_id}/may")).get_json())["record_resignation"]

    assert (await offered(secretary, "arbustum"), await offered(secretary, "treasurer")) == ("bt", "kurt")
    assert await offered(chair, "arbustum") is None, "a chair resigns for themselves"
    director = await authenticated_client("jorn")
    assert await offered(director, "arbustum") is None, "a director is not the Secretary"
    assert await offered(secretary, "secretary") is None, "the Secretary resigns their own office as anybody does"
    async with store.LOCK:
        roster = await store.load()
        changes.terminate(roster.bodies, project="boyau", on=MEETING)
        await store.save(roster, [store.Change("boyau", "ended")], store.Provenance("api", by="dle"))
    assert await offered(secretary, "boyau") is None, "an ended body is resigned from by nobody"
    assert (await secretary.post("/api/roster/record/treasurer/resign", json={"uid": "kurt"})).status_code == 200
    assert await offered(secretary, "treasurer") is None, "nobody holds a vacant office"


async def test_before_the_flip_no_resignation_is_offered_to_record(authenticated_client) -> None:
    secretary = await authenticated_client("dle", roles="secretary")

    may = await (await secretary.get("/api/roster/record/arbustum/may")).get_json()

    assert may["record_resignation"] is None


async def test_of_record_an_offices_advisory_committee_is_shown_and_changed_from_the_roster(
    authenticated_client, of_record
) -> None:
    """The record keeps an office's advisory committee where it keeps a PMC; the history and a refusal call it what
    it is. Which of BAT's office pages show it is BAT's."""
    secretary = await authenticated_client("dle", roles="secretary")
    member = await authenticated_client("jorn")

    added = await secretary.post("/api/roster/record/treasurer/pmc", json={"uid": "jorn"})
    refused = await member.delete("/api/roster/record/treasurer/pmc/bt")

    assert added.status_code == 200, await added.get_data(as_text=True)
    events = await (await secretary.get("/api/roster/record/treasurer/events")).get_json()
    assert events[0]["summary"].startswith("jorn joined as an advisory committee member on ")
    assert "off the advisory committee of Treasurer" in await refused.get_data(as_text=True)


async def test_of_record_an_advisory_committee_is_written_to_committee_info_and_read_back(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """committee-info.txt lists an office's advisory committee in section 3, under the office's name. Kept
    only in the record, a member would be dropped the next time an edit round the roster is read back -
    and BAT, which reads the office from the files, would show it to nobody but the Secretary."""
    from app.roster import feed

    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/treasurer/pmc", json={"uid": "jorn"})).status_code == 200
    committee_info.edit_round_the_roster(File.CI_TXT, "* Boyau  (est.", "* Boyau   (est.")

    await feed.reread()

    assert "\n* Treasurer" in committee_info.text(File.CI_TXT)
    assert (await store.load()).bodies["treasurer"].members() == ["jorn"]


async def test_of_record_details_are_refused_blank_or_not_a_web_address_and_on_an_office(
    authenticated_client, of_record
) -> None:
    """A PMC's mailing lists are read from its site, and an office has no entry in committee-info.yaml to
    keep either detail in: a write that would lose either is refused, and an office is not offered it."""
    secretary = await authenticated_client("dle", roles="secretary")

    blank = await secretary.patch("/api/roster/record/arbustum", json={"site": "  "})
    not_a_site = await secretary.patch("/api/roster/record/arbustum", json={"site": "arbustum.apache.org"})
    office = await secretary.patch("/api/roster/record/treasurer", json={"description": "Money"})
    trimmed = await secretary.patch("/api/roster/record/arbustum", json={"description": "  Trees  "})

    assert (blank.status_code, not_a_site.status_code, office.status_code) == (400, 400, 409)
    assert (await trimmed.get_json())["description"] == "Trees"
    assert (await (await secretary.get("/api/roster/record/treasurer/may")).get_json())["details"] is False


async def test_of_record_a_pmcs_site_is_on_apache_org_and_only_the_secretary_moves_its_lists(
    authenticated_client, of_record
) -> None:
    """The board's mail about a PMC goes to private@ the subdomain its site is on: a chair setting a site
    elsewhere would send it to another PMC's list, or to none."""
    chair = await authenticated_client("bt")
    secretary = await authenticated_client("dle", roles="secretary")

    elsewhere = await chair.patch("/api/roster/record/arbustum", json={"site": "https://arbustum.example.org/"})
    lookalike = await chair.patch(
        "/api/roster/record/arbustum", json={"site": "https://arbustum.apache.org.example.com/"}
    )
    another_pmcs = await chair.patch("/api/roster/record/arbustum", json={"site": "https://brand.apache.org/"})
    its_own = await chair.patch("/api/roster/record/arbustum", json={"site": "https://arbustum.apache.org/"})
    moved = await secretary.patch("/api/roster/record/arbustum", json={"site": "https://shrubs.apache.org/"})

    assert (elsewhere.status_code, lookalike.status_code) == (400, 400)
    assert (another_pmcs.status_code, its_own.status_code) == (403, 200)
    assert moved.status_code == 200
    assert (await store.load()).bodies["arbustum"].site == "https://shrubs.apache.org/"


async def test_of_record_a_pmcs_site_is_on_a_list_domain_of_its_own_in_any_case(
    authenticated_client, of_record
) -> None:
    """www.apache.org is the Foundation's site and names no list: a PMC moved onto it would have no private
    list, and its notices would go nowhere. A host names the same lists whatever case it is written in."""
    chair = await authenticated_client("bt")
    secretary = await authenticated_client("dle", roles="secretary")

    onto_www = await secretary.patch("/api/roster/record/boyau", json={"site": "https://www.apache.org/boyau/"})
    onto_www_upper = await secretary.patch("/api/roster/record/boyau", json={"site": "https://WWW.apache.org/boyau/"})
    its_own_upper = await chair.patch("/api/roster/record/arbustum", json={"site": "https://ARBUSTUM.apache.org/"})

    assert (onto_www.status_code, onto_www_upper.status_code) == (400, 400)
    assert its_own_upper.status_code == 200
    assert (await store.load()).bodies["boyau"].site == "https://boyau.apache.org/"


async def test_of_record_an_advisory_committee_s_first_day_is_not_the_day_its_office_was_established(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """Section 3 heads an office's block with when its advisory committee began. Read back as the office's
    own, it became the day the office was established."""
    from app.roster import feed

    secretary = await authenticated_client("dle", roles="secretary")
    added = await secretary.post("/api/roster/record/treasurer/pmc", json={"uid": "jorn", "joined": "2019-04-02"})
    assert added.status_code == 200
    committee_info.edit_round_the_roster(File.CI_TXT, "* Boyau  (est.", "* Boyau   (est.")

    await feed.reread()

    assert "* Treasurer" in committee_info.text(File.CI_TXT)
    assert "(est. 04/2019)" in committee_info.text(File.CI_TXT)
    assert (await store.load()).bodies["treasurer"].established is None


async def test_of_record_an_advisory_committee_heading_written_by_hand_survives_the_next_write(
    authenticated_client, committee_info: CommitteeInfoCopy
) -> None:
    """An unrelated write rendered an office's heading from its earliest member's day, over what was written."""
    from app.roster import feed

    secretary = await authenticated_client("dle", roles="secretary")
    added = await secretary.post("/api/roster/record/treasurer/pmc", json={"uid": "jorn", "joined": "2019-04-02"})
    assert added.status_code == 200
    committee_info.edit_round_the_roster(File.CI_TXT, "(est. 04/2019)", "(est. 01/2010)")
    await feed.reread()

    assert (await secretary.post("/api/roster/record/arbustum/pmc", json={"uid": "kurt"})).status_code == 200

    assert "(est. 01/2010)" in committee_info.text(File.CI_TXT)


async def test_of_record_anybody_on_the_pmc_adds_a_committer_and_only_its_chair_takes_one_off(
    authenticated_client, of_record
) -> None:
    """With the vote behind it, which the history and the notice to the PMC's private list carry."""
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/boyau/pmc", json={"uid": "jorn"})).status_code == 200
    member = await authenticated_client("jorn")
    outsider = await authenticated_client("ked")
    chair = await authenticated_client("zulalila")
    vote = "https://lists.apache.org/thread/4x0zq1mk8kq3v5lq2c9yq7r0n6d2bh3f"

    refused_votes = [
        await member.post("/api/roster/record/boyau/committers", json={"uid": "newbie", "vote": given})
        for given in (
            "a vote",
            "http://lists.apache.org/thread/x",
            "javascript:alert(1)",
            f"https://lists.apache.org/{'x' * 500}",
        )
    ]
    added = await member.post("/api/roster/record/boyau/committers", json={"uid": "newbie", "vote": f" {vote} "})
    refused = await outsider.post("/api/roster/record/boyau/committers", json={"uid": "other"})
    may = await (await member.get("/api/roster/record/boyau/may")).get_json()

    assert [r.status_code for r in refused_votes] == [400, 400, 400, 400], "not a page, not https, too long"
    assert (added.status_code, refused.status_code) == (200, 403)
    assert may["committers"] == {"add": True, "remove": None}
    [event] = (await (await member.get("/api/roster/record/boyau/events")).get_json())[:1]
    assert (event["by"], event["vote"]) == ("jorn", vote)
    [change] = [
        c for c in await roster_service.get_roster_changes() if c.change == "committer-joined" and c.uid == "newbie"
    ]
    assert (change.source, change.by, change.vote) == ("api", "jorn", vote)
    assert (await member.delete("/api/roster/record/boyau/committers/newbie")).status_code == 403
    assert (await chair.delete("/api/roster/record/boyau/committers/newbie")).status_code == 200


# --- a committer leaving -----------------------------------------------------------------------------


async def _committers(secretary: Any, *uids: str, pmc: bool = False) -> None:
    """Arbustum's committers, added by the Secretary - and its PMC members too, where `pmc` - joined in
    January, so that any day this tests they leave on is after it."""
    joined = {"joined": "2025-01-01"}
    for uid in uids:
        if pmc:
            added = await secretary.post("/api/roster/record/arbustum/pmc", json={"uid": uid, **joined})
            assert added.status_code == 200
        added = await secretary.post("/api/roster/record/arbustum/committers", json={"uid": uid, **joined})
        assert added.status_code == 200


async def _listed() -> tuple[list[str], list[str]]:
    """Who is on Arbustum's PMC now, and who is one of its committers."""
    body = (await store.load()).bodies["arbustum"]
    return body.members(), sorted(m.uid for m in body.committers or [] if m.current)


async def test_a_committer_takes_themselves_off_and_nobody_else(authenticated_client) -> None:
    """Committers are the roster's own list, so going is not waiting on the flip: any committer may leave
    at any time. Taking somebody else off stays the chair's."""
    await _a_committer_leaves(authenticated_client)


async def test_of_record_a_committer_takes_themselves_off_and_nobody_else(authenticated_client, of_record) -> None:
    await _a_committer_leaves(authenticated_client)


async def _a_committer_leaves(authenticated_client: Any) -> None:
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "jorn", "kurt")
    committer = await authenticated_client("jorn")

    somebody_else = await committer.delete("/api/roster/record/arbustum/committers/kurt")
    themselves = await committer.delete("/api/roster/record/arbustum/committers/jorn?left=2025-06-20")

    assert somebody_else.status_code == 403
    assert themselves.status_code == 200, await themselves.get_data(as_text=True)
    assert (await _listed())[1] == ["kurt"]
    [event] = [e for e in await roster_service.get_roster_events("arbustum") if e.by == "jorn"]
    assert event.summary == "jorn left as a committer on 2025-06-20"


async def test_of_record_a_pmc_member_leaves_the_committers_and_chooses_whether_the_pmc_too(
    authenticated_client, of_record, monkeypatch
) -> None:
    """Leaving both is one request and one save: both memberships end, or neither does."""
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "jorn", "kurt", pmc=True)
    saves: list[list[str]] = []
    save = files.save

    async def counted(roster: Any, said: list[store.Change], provenance: Any, **kw: Any) -> None:
        saves.append([change.summary for change in said])
        await save(roster, said, provenance, **kw)

    monkeypatch.setattr(files, "save", counted)
    staying = await authenticated_client("jorn")
    going = await authenticated_client("kurt")

    stayed = await staying.delete("/api/roster/record/arbustum/committers/jorn?left=2025-06-20")
    left = await going.delete("/api/roster/record/arbustum/committers/kurt?left=2025-06-20&also=pmc")

    assert (stayed.status_code, left.status_code) == (200, 200), await left.get_data(as_text=True)
    assert await _listed() == (["bt", "jorn"], [])
    assert saves == [
        ["jorn left as a committer on 2025-06-20"],
        ["kurt left as a committer on 2025-06-20", "kurt left as a PMC member on 2025-06-20"],
    ]
    logged = await roster_service.get_roster_changes()
    ended = sorted((c.change, c.by) for c in logged if c.uid == "kurt" and c.change.endswith("left"))
    assert ended == [("committer-left", "kurt"), ("left", "kurt")], "each is noticed, as kurt's own"


async def test_leaving_the_pmc_too_waits_for_the_flip_and_changes_nothing(authenticated_client) -> None:
    """Before it, the PMC is committee-info.txt's - and the committers list is not left on its own either."""
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "bt")
    chair = await authenticated_client("bt")

    refused = await chair.delete("/api/roster/record/arbustum/committers/bt?also=pmc")

    assert refused.status_code == 409
    assert "committee-info.txt is of record for a PMC's members" in await refused.get_data(as_text=True)
    assert await _listed() == (["bt"], ["bt"])


async def test_of_record_the_chair_leaves_the_committers_and_not_the_pmc(authenticated_client, of_record) -> None:
    """The chair resigns the chair before leaving the PMC, as without the committers."""
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "bt", "kurt", pmc=True)
    chair = await authenticated_client("bt")
    member = await authenticated_client("kurt")

    refused = await chair.delete("/api/roster/record/arbustum/committers/bt?also=pmc")
    not_theirs = await member.delete("/api/roster/record/arbustum/committers/bt?also=pmc")
    # the chair takes kurt off the committers, and only kurt takes kurt off the PMC: both, or neither
    half_theirs = await chair.delete("/api/roster/record/arbustum/committers/kurt?also=pmc")
    unknown = [
        await member.delete(f"/api/roster/record/arbustum/committers/kurt?{query}")
        for query in ("also=board", "also=pmc&also=board", "also=pmc&also=pmc", "also=")
    ]

    assert refused.status_code == 409
    assert "bt chairs Arbustum: the chair is resigned first" in await refused.get_data(as_text=True)
    assert not_theirs.status_code == 403, "nobody but bt, the Secretary or an admin takes bt off the PMC"
    assert half_theirs.status_code == 403
    assert [r.status_code for r in unknown] == [400, 400, 400, 400]
    assert await _listed() == (["bt", "kurt"], ["bt", "kurt"])
    assert (await chair.delete("/api/roster/record/arbustum/committers/bt")).status_code == 200


async def test_of_record_a_save_that_fails_after_the_commit_says_the_committers_were_not_left(
    authenticated_client, committee_info: CommitteeInfoCopy, monkeypatch
) -> None:
    """committee-info.txt carries the PMC and not the committers: read back at the next write, the file
    gives back the PMC half of a leave of both, and never the committers half. Asked again, both are made."""
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "kurt", pmc=True)
    member = await authenticated_client("kurt")
    save = store.save

    async def broken(*_args, **_kwargs) -> None:
        raise ConnectionError("the database went away")

    monkeypatch.setattr(store, "save_committed", broken)
    failed = await member.delete("/api/roster/record/arbustum/committers/kurt?also=pmc")
    monkeypatch.setattr(store, "save", save)

    assert failed.status_code == 500
    said = await failed.get_data(as_text=True)
    assert "committee-info.txt does not carry committers, so kurt is still one of them" in said
    assert "Ask again to take kurt off the committers" in said
    again = await member.delete("/api/roster/record/arbustum/committers/kurt?also=pmc")
    assert again.status_code == 200, await again.get_data(as_text=True)
    assert await _listed() == (["bt"], [])


async def test_nobody_leaves_a_pmc_that_has_ended_but_the_secretary_still_changes_it(authenticated_client) -> None:
    """Its committers are kept as they were when it ended; the Secretary and an admin may still correct them."""
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "jorn", "kurt")
    async with store.LOCK:
        roster = await store.load()
        roster.bodies["arbustum"].retired = "2025-06-18"
        await store.save(roster, [store.Change("arbustum", "ended")], store.Provenance("feed"))
    committer = await authenticated_client("jorn")

    may = await (await committer.get("/api/roster/record/arbustum/may")).get_json()
    refused = await committer.delete("/api/roster/record/arbustum/committers/jorn")
    corrected = await secretary.delete("/api/roster/record/arbustum/committers/kurt")

    assert may["committers"]["remove"] is None
    assert refused.status_code == 403
    assert "Arbustum has ended" in await refused.get_data(as_text=True)
    assert corrected.status_code == 200
    assert (await _listed())[1] == ["jorn"]


async def test_each_reader_is_told_whose_committership_they_may_end(authenticated_client) -> None:
    """`any` for the Secretary, an admin and the PMC's chair; `self` for a committer, before the flip as
    after it; null for anybody else - as `pmc.remove` says it of the PMC."""
    secretary = await authenticated_client("dle", roles="secretary")
    await _committers(secretary, "jorn")

    offered = {}
    for uid, granted in (("dle", "secretary"), ("bt", ""), ("jorn", ""), ("ked", "")):
        reader = await authenticated_client(uid, roles=granted)
        offered[uid] = (await (await reader.get("/api/roster/record/arbustum/may")).get_json())["committers"]["remove"]

    assert offered == {"dle": "any", "bt": "any", "jorn": "self", "ked": None}


async def test_of_record_an_officer_keeps_their_own_advisory_committee(authenticated_client, of_record) -> None:
    officer = await authenticated_client("kurt")
    other = await authenticated_client("ked")

    added = await officer.post("/api/roster/record/treasurer/pmc", json={"uid": "jorn"})
    refused = await other.post("/api/roster/record/treasurer/pmc", json={"uid": "ked"})
    may = await (await officer.get("/api/roster/record/treasurer/may")).get_json()
    removed = await officer.delete("/api/roster/record/treasurer/pmc/jorn")

    assert (added.status_code, refused.status_code, removed.status_code) == (200, 403, 200)
    assert may["pmc"] == {"add": True, "remove": "any"}
    assert (await (await other.get("/api/roster/record/treasurer/may")).get_json())["pmc"]["add"] is False
