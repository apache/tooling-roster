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

"""A body the record moved to another id, as migration 0010 moved Responsible AI from `responsibleai` to `rai`: read
again from the files under its new id, it keeps what only the record holds and is no change the board decides; its
history is found under the id it had; and a document of the board records feed that names the old id is laid over
the body (`feed.apply_document`)."""

from __future__ import annotations

import copy
import datetime
from typing import TYPE_CHECKING, Any

import pytest

from app import config
from app.roster import feed, layout, rendering, store
from app.roster import service as roster_service
from app.roster.record import Body, Former, Kind
from app.roster.tables import RosterBody, RosterEvent
from app.roster.working_copy import File

if TYPE_CHECKING:
    import pathlib

MEETING = "2026-12-16"
ESTABLISHED = "2025-04-16"
MOVED = Former(id="responsibleai", name="Responsible AI")


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published or decided, for the reading that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


@pytest.fixture
async def seeded(running_app) -> Any:
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        yield


# --- read again from the files ----------------------------------------------------------------------


def _files_edited(working_copy: pathlib.Path, edits: list[tuple[str, str, str]]) -> None:
    board = working_copy / "committers" / "board"
    for name, old, new in edits:
        text = (board / name).read_text(encoding="utf-8")
        assert old in text, f"the fixture's {name} has no {old!r}"
        (board / name).write_text(text.replace(old, new), encoding="utf-8")


async def _moved_as_the_migration_leaves_it() -> None:
    """The fixture's W3C Relations as Responsible AI was in the record: an office with a line and the day it was
    established, which the files do not carry, moved from `responsibleai` to `rai`, its events under the old id."""
    office = (await store.load()).bodies["w3crelations"]
    moved = Body.model_validate(
        {
            **office.document(),
            "id": "rai",
            "name": "Responsible AI",
            "established": ESTABLISHED,
            "reports_to": "president",
            "reports_to_since": ESTABLISHED,
            "former": [MOVED.model_dump(exclude_none=True)],
        }
    )
    events = [
        RosterEvent(body_id="responsibleai", source="feed", summary="office created by the board", publication="a/1"),
        RosterEvent(body_id="responsibleai", source="feed", summary="reports to president", publication="a/1"),
    ]
    row = RosterBody(id=moved.id, kind=str(moved.kind), current=moved.current, document=moved.document())
    await roster_service.save_roster([row], events, removed=["w3crelations"])


async def _read_again_as_rai(working_copy: pathlib.Path, established: str) -> store.Roster:
    """The files listing Responsible AI under `rai`, its yaml entry with `established` after its name, read again."""
    _files_edited(
        working_copy,
        [
            (File.CI_TXT.value, "W3C Relations", "Responsible AI"),
            (
                File.CI_YAML.value,
                "  w3crelations:\n    :name: W3C Relations\n",
                f"  rai:\n    :name: Responsible AI\n{established}",
            ),
        ],
    )
    await feed.reread()
    return await store.load()


async def test_a_body_moved_to_the_id_the_files_give_it_is_read_again_as_itself(seeded, working_copy) -> None:
    await _moved_as_the_migration_leaves_it()

    roster = await _read_again_as_rai(working_copy, "    :established: 2025-04\n")

    bodies = roster.bodies
    rai = bodies["rai"]
    assert [b.id for b in bodies.values() if b.name == "Responsible AI"] == ["rai"]
    assert (rai.kind, rai.holder) == (Kind.ADDITIONAL_OFFICE, "eberzins")
    assert (rai.reports_to, rai.reports_to_since, rai.established) == ("president", ESTABLISHED, ESTABLISHED)
    assert rai.former == [MOVED]
    # the id moved and the name did not: no previous name for the yaml to say
    assert roster.layout is not None
    assert [key for key, _ in rendering.additions(bodies, roster.layout) if key == ":previous_name"] == []
    assert ":previous_name" not in rendering.render_yaml_data(bodies, roster.layout)[":cttees"]["rai"]
    since = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1)
    assert [row.summary for row in await roster_service.get_roster_readbacks_since(since)] == []
    history = await roster_service.get_body_events([*(f.id for f in rai.former), rai.id])
    assert [event.summary for event in history if event.body_id == "responsibleai"] == [
        "office created by the board",
        "reports to president",
    ]


@pytest.mark.parametrize(
    ("written", "kept"),
    [
        ("", ESTABLISHED),
        ("    :established: 2025-04\n", ESTABLISHED),
        ("    :established: 07/2026\n", ESTABLISHED),
        ("    :established: 2025-05\n", "2025-05"),
    ],
    ids=["none", "its month", "a format the reader does not read", "another month"],
)
async def test_the_record_s_establishment_stays_where_the_files_say_none_or_less(
    seeded, working_copy, written: str, kept: str
) -> None:
    """What only the record holds: the files say the month at most, and an office's often nothing at all. Where they
    say another day, theirs is the day."""
    await _moved_as_the_migration_leaves_it()

    roster = await _read_again_as_rai(working_copy, written)

    assert roster.bodies["rai"].established == kept


def test_the_yaml_s_previous_name_is_the_newest_name_the_body_had_that_is_not_its_own() -> None:
    renamed = Body(id="causeway", kind=Kind.PMC, name="Causeway", former=[Former(id="boyau", name="Boyau")])
    moved_after = renamed.model_copy(update={"former": [*renamed.former, Former(id="causeway-old", name="Causeway")]})

    assert layout.yaml_value(renamed, ":previous_name") == "Boyau"
    assert layout.yaml_value(moved_after, ":previous_name") == "Boyau"
    assert layout.yaml_value(_office("rai", "Responsible AI", "jgenender", MOVED), ":previous_name") is None


# --- laid over by the feed ------------------------------------------------------------------------------


def _office(body_id: str, name: str, holder: str, *former: Former, **facts: Any) -> Body:
    return Body(id=body_id, kind=Kind.ADDITIONAL_OFFICE, name=name, holder=holder, former=list(former), **facts)


def _roster(*bodies: Body) -> store.Roster:
    president = Body(id="president", kind=Kind.EXECUTIVE_OFFICE, name="President", holder="rubys")
    rai = _office("rai", "Responsible AI", "jgenender", MOVED, established=ESTABLISHED)
    return store.Roster(bodies={body.id: body for body in (president, rai, *bodies)}, layout=None)


def _document(
    *decisions: dict[str, Any], appointments: tuple[dict[str, Any], ...] = (), meeting: str = MEETING
) -> dict[str, Any]:
    return {"meeting": meeting, "sequence": 1, "decisions": list(decisions), "appointments": list(appointments)}


def _appointment(office: str, uid: str) -> dict[str, Any]:
    return {"office": office, "person": uid, "verb": "appointed"}


def _established(office: str) -> dict[str, Any]:
    """The decision that created the office, as a meeting published again carries it."""
    return {
        "title": "Establish the Office of Vice President, Responsible AI",
        "entity": office,
        "reports_to": "president",
        "actions": [{"verb": "establish-office", "project": office, "name": "Responsible AI", "holder": "jgenender"}],
    }


def test_an_appointment_to_the_id_a_body_had_is_an_appointment_to_the_body() -> None:
    roster = _roster()

    made, _vacated, refused = feed.apply_document(
        roster, _document(appointments=(_appointment("responsibleai", "bt"),))
    )

    assert (refused, [c.body_id for c in made]) == ([], ["rai"])
    assert roster.bodies["rai"].holder == "bt"
    assert "responsibleai" not in roster.bodies


def test_a_decision_naming_the_id_a_body_had_is_laid_over_the_body() -> None:
    roster = _roster()
    ended = {
        "title": "Terminate the Office of Vice President, Responsible AI",
        "entity": "responsibleai",
        "actions": [{"verb": "terminate-office", "project": "responsibleai"}],
    }

    made, _vacated, refused = feed.apply_document(roster, _document(ended))

    assert (refused, [c.body_id for c in made]) == ([], ["rai"])
    assert roster.bodies["rai"].retired == MEETING
    assert "responsibleai" not in roster.bodies


def test_the_line_a_decision_sets_on_the_id_an_office_had_is_the_office_s() -> None:
    roster = _roster()
    line = {"title": "Responsible AI serves at the direction of the board", "entity": "responsibleai"}

    made, _vacated, refused = feed.apply_document(roster, _document({**line, "reports_to": "board"}))

    assert (refused, [c.body_id for c in made]) == ([], ["rai"])
    assert (roster.bodies["rai"].reports_to, roster.bodies["rai"].reports_to_since) == ("board", MEETING)


def test_a_line_to_the_id_an_office_had_ends_at_the_office() -> None:
    roster = _roster(_office("assistantrai", "Assistant Responsible AI", "bt"))
    line = {"title": "The assistant serves the VP", "entity": "assistantrai", "reports_to": "responsibleai"}

    _made, _vacated, refused = feed.apply_document(roster, _document(line))

    assert (refused, roster.bodies["assistantrai"].reports_to) == ([], "rai")


@pytest.mark.parametrize("office", ["responsibleai", "rai"])
def test_the_establishment_published_again_changes_nothing_under_either_id(office: str) -> None:
    roster = _roster()
    roster.bodies["rai"].reports_to, roster.bodies["rai"].reports_to_since = "president", ESTABLISHED
    before = copy.deepcopy(roster.bodies)

    made, vacated, refused = feed.apply_document(roster, _document(_established(office), meeting=ESTABLISHED))

    assert (made, vacated, refused) == ([], [], [])
    assert roster.bodies == before


def test_a_rename_published_again_changes_nothing() -> None:
    renamed = Body(
        id="causeway",
        kind=Kind.PMC,
        name="Causeway",
        chair="bt",
        former=[Former(id="boyau", name="Boyau", until=MEETING)],
    )
    roster = _roster(renamed)
    before = copy.deepcopy(roster.bodies)
    rename = {
        "verb": "rename",
        "project": "causeway",
        "previous": "boyau",
        "name": "Causeway",
        "previous_name": "Boyau",
    }

    made, vacated, refused = feed.apply_document(roster, _document({"title": "Rename Boyau", "actions": [rename]}))

    assert (made, vacated, refused) == ([], [], [])
    assert roster.bodies == before


@pytest.mark.parametrize(
    "holder",
    [
        _office("responsibleai", "Responsible Artificial Intelligence", "jorn"),
        _office("responsibleai", "Responsible AI", "jorn", retired="2026-01-21"),
    ],
    ids=["a current body", "an ended body"],
)
def test_an_id_the_record_holds_is_never_followed(holder: Body) -> None:
    roster = _roster(holder)

    feed.apply_document(roster, _document(appointments=(_appointment("responsibleai", "bt"),)))

    assert roster.bodies["rai"].holder == "jgenender"


def test_an_id_two_current_bodies_had_is_not_followed() -> None:
    roster = _roster(_office("airesponsibility", "AI Responsibility", "jorn", MOVED))

    made, _vacated, _refused = feed.apply_document(
        roster, _document(appointments=(_appointment("responsibleai", "bt"),))
    )

    assert made == []
    assert (roster.bodies["rai"].holder, roster.bodies["airesponsibility"].holder) == ("jgenender", "jorn")


def _causeway() -> Body:
    """A PMC renamed from Boyau: `boyau` is a former id of a current body."""
    return Body(
        id="causeway",
        kind=Kind.PMC,
        name="Causeway",
        chair="bt",
        former=[Former(id="boyau", name="Boyau", until=MEETING)],
    )


def test_a_new_pmc_established_under_an_id_a_body_had_is_a_new_body() -> None:
    roster = _roster(_causeway())
    establish = {"verb": "establish", "project": "boyau", "name": "Boyau", "chair": "jorn", "members": ["jorn"]}

    made, _vacated, refused = feed.apply_document(
        roster, _document({"title": "Establish Boyau", "actions": [establish]})
    )

    assert (refused, [c.body_id for c in made]) == ([], ["boyau"])
    assert (roster.bodies["boyau"].kind, roster.bodies["boyau"].chair) == (Kind.PMC, "jorn")
    assert roster.bodies["causeway"].chair == "bt"


def test_a_new_office_established_under_an_id_an_office_had_is_a_new_office_and_its_line_is_its_own() -> None:
    roster = _roster()
    created = {
        "title": "Establish the Office of Vice President, Responsible Infrastructure",
        "entity": "responsibleai",
        "reports_to": "president",
        "actions": [
            {
                "verb": "establish-office",
                "project": "responsibleai",
                "name": "Responsible Infrastructure",
                "holder": "bt",
            }
        ],
    }

    _made, _vacated, refused = feed.apply_document(
        roster, _document(created, appointments=(_appointment("responsibleai", "bt"),))
    )

    assert refused == []
    office = roster.bodies["responsibleai"]
    assert (office.name, office.holder, office.reports_to) == ("Responsible Infrastructure", "bt", "president")
    assert (roster.bodies["rai"].holder, roster.bodies["rai"].reports_to) == ("jgenender", None)


def test_a_merge_into_the_id_a_pmc_had_is_a_merge_into_the_pmc() -> None:
    roster = _roster(_causeway(), Body(id="kununu", kind=Kind.PMC, name="Kununu", chair="jorn"))
    ended = {
        "verb": "terminate",
        "project": "kununu",
        "destination": {"kind": "project", "project": "boyau", "members": ["jorn"]},
    }

    made, _vacated, refused = feed.apply_document(roster, _document({"title": "Merge Kununu", "actions": [ended]}))

    assert (refused, [c.body_id for c in made]) == ([], ["kununu", "causeway"])
    assert roster.bodies["kununu"].merged_into == "causeway"
    assert roster.bodies["causeway"].members() == ["jorn"]


def test_a_rename_to_an_id_a_body_had_is_not_followed() -> None:
    roster = _roster(Body(id="kununu", kind=Kind.PMC, name="Kununu", chair="jorn"))
    rename = {
        "verb": "rename",
        "project": "responsibleai",
        "previous": "kununu",
        "name": "Responsible Kununu",
        "previous_name": "Kununu",
    }

    made, vacated, refused = feed.apply_document(roster, _document({"title": "Rename Kununu", "actions": [rename]}))

    assert (refused, vacated, [c.body_id for c in made]) == ([], ["kununu"], ["responsibleai"])
    assert roster.bodies["responsibleai"].name == "Responsible Kununu"
    assert roster.bodies["rai"].name == "Responsible AI"
