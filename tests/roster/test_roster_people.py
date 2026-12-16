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

"""What the roster records of one person, at `GET /api/roster/people/<uid>`. BAT's page of a person, at
`/roster/people/<uid>`, asks it, and stays in BAT.

The fixture's committee-info.txt: bt chairs Arbustum and is on its PMC, liam chairs Conferences (a
President's committee) without section 3 listing him, kurt is the Treasurer, eberzins holds W3C Relations,
and jorn is a director and the President. Nobody is a committer until a test adds one. The directory, on
loopback, knows nobody, so who is somebody is the record's answer unless a test says the directory knows
them.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest
from asfauthz.quart import service_http

from app import config
from app.directory import client as directory
from app.roster import changes, person, store
from app.roster import roles as roster_roles
from app.roster.record import VACANT, Body, Kind, Membership
from tests.fakes import roles
from tests.fakes.serving import nowhere

if TYPE_CHECKING:
    from tests.fakes.directory import DirectoryFake

NOTHING = {"director": None, "offices": [], "pmcs": [], "committees": [], "committers": []}


@pytest.fixture(autouse=True)
def _the_services_answer(app, directory_fake, board_records_fake, monkeypatch) -> None:
    """The directory answers, and knows nobody until a test adds an account; the board records feed answers, with
    nothing published, for the first read that seeds the roster. jorn and halldor, who sign in with no role the test
    login grants, have accounts all the same, and the roles are not read again from the directory, which would know
    nobody."""
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    roles.holding(monkeypatch, known=["jorn", "halldor"])

    async def held() -> None:
        pass

    monkeypatch.setattr(roster_roles, "refresh", held)


async def _changed(change: Any, body_id: str, summary: str) -> None:
    """Change the record as the feed or the API would, once the first read has seeded it."""
    await person.bodies()
    async with store.LOCK:
        roster = await store.load()
        change(roster)
        await store.save(roster, [store.Change(body_id, summary)], store.Provenance("feed"))


async def _person(client: Any, uid: str) -> dict[str, Any]:
    response = await client.get(f"/api/roster/people/{uid}")
    assert response.status_code == 200, await response.get_data(as_text=True)
    return await response.get_json()


async def test_a_committer_is_answered_with_the_project_and_the_day(authenticated_client) -> None:
    secretary = await authenticated_client("dle", roles="secretary")
    added = await secretary.post(
        "/api/roster/record/arbustum/committers", json={"uid": "coder", "joined": "2025-06-20"}
    )
    assert added.status_code == 200

    answer = await _person(await authenticated_client("jorn"), "coder")

    assert answer == {
        **NOTHING,
        "uid": "coder",
        "committers": [{"id": "arbustum", "name": "Arbustum", "kind": "pmc", "joined": "2025-06-20"}],
    }


async def test_a_pmc_member_and_its_chair_are_told_apart(authenticated_client) -> None:
    await _changed(
        lambda roster: roster.bodies["arbustum"].pmc.append(Membership(uid="kbrown", joined="2024-03-11")),
        "arbustum",
        "kbrown joined the PMC",
    )
    client = await authenticated_client("jorn")

    member = await _person(client, "kbrown")
    chair = await _person(client, "bt")

    assert member["pmcs"] == [
        {"id": "arbustum", "name": "Arbustum", "kind": "pmc", "joined": "2024-03-11", "chair": False}
    ]
    assert chair["pmcs"] == [
        {"id": "arbustum", "name": "Arbustum", "kind": "pmc", "joined": "2001-01-01", "chair": True}
    ]
    assert (member["committees"], chair["committees"]) == ([], [])


async def test_a_committees_chair_section_3_does_not_list_still_chairs_it(authenticated_client) -> None:
    answer = await _person(await authenticated_client("jorn"), "liam")

    assert answer["committees"] == [
        {"id": "concom", "name": "Conferences", "kind": "presidents-committee", "joined": None, "chair": True}
    ]
    assert answer["pmcs"] == []


async def test_a_seat_on_an_offices_advisory_committee_is_a_committee_and_not_the_office(authenticated_client) -> None:
    await _changed(
        lambda roster: roster.bodies["w3crelations"].pmc.append(Membership(uid="adviser", joined="2025-01-02")),
        "w3crelations",
        "adviser joined the advisory committee",
    )

    answer = await _person(await authenticated_client("jorn"), "adviser")

    assert answer["committees"] == [
        {
            "id": "w3crelations",
            "name": "W3C Relations",
            "kind": "additional-office",
            "joined": "2025-01-02",
            "chair": False,
        }
    ]
    assert answer["offices"] == []


async def test_an_office_holder_is_answered_with_the_office(authenticated_client) -> None:
    answer = await _person(await authenticated_client("jorn"), "kurt")

    assert answer == {
        **NOTHING,
        "uid": "kurt",
        "offices": [{"id": "treasurer", "name": "Treasurer", "kind": "executive-office"}],
    }


async def test_a_director_is_answered_as_one_beside_the_office_they_hold(authenticated_client) -> None:
    answer = await _person(await authenticated_client("halldor"), "jorn")

    assert answer["director"] == {"joined": None}, "the directors table has no dates"
    assert [office["id"] for office in answer["offices"]] == ["president"]
    assert (await _person(await authenticated_client("jorn"), "kurt"))["director"] is None


async def test_a_director_the_feed_seated_is_answered_with_the_day(authenticated_client) -> None:
    await _changed(
        lambda roster: roster.bodies["board"].pmc.append(Membership(uid="seated", joined="2026-01-05")),
        "board",
        "seated joined the board",
    )

    assert (await _person(await authenticated_client("jorn"), "seated"))["director"] == {"joined": "2026-01-05"}


async def test_a_pmc_seat_that_ended_is_not_a_seat_now(authenticated_client) -> None:
    await _changed(
        lambda roster: roster.bodies["arbustum"].pmc.append(
            Membership(uid="former", joined="2020-01-02", left="2024-06-30")
        ),
        "arbustum",
        "former left the PMC",
    )

    assert await _person(await authenticated_client("jorn"), "former") == {**NOTHING, "uid": "former"}


async def test_each_kind_is_in_the_order_of_the_bodies_names_not_their_ids(authenticated_client) -> None:
    await _changed(
        lambda roster: setattr(roster.bodies["arbustum"], "committers", [Membership(uid="both", joined="2025-01-02")]),
        "arbustum",
        "both joined as a committer",
    )
    # an id that sorts after arbustum, for a name that sorts before it
    aardvark = Body(
        id="zzaardvark", kind=Kind.PMC, name="Aardvark", committers=[Membership(uid="both", joined="2025-01-03")]
    )
    await _changed(lambda roster: roster.bodies.__setitem__(aardvark.id, aardvark), aardvark.id, "established")

    answer = await _person(await authenticated_client("jorn"), "both")

    assert [c["name"] for c in answer["committers"]] == ["Aardvark", "Arbustum"]


async def test_an_office_that_ended_is_not_held_and_its_holder_is_on_nothing(authenticated_client) -> None:
    await _changed(
        lambda roster: changes.terminate_office(roster.bodies, office="w3crelations", on="2025-06-18"),
        "w3crelations",
        "ended",
    )

    answer = await _person(await authenticated_client("jorn"), "eberzins")

    assert answer == {**NOTHING, "uid": "eberzins"}


async def test_somebody_who_left_everything_is_answered_with_nothing(authenticated_client) -> None:
    secretary = await authenticated_client("dle", roles="secretary")
    assert (await secretary.post("/api/roster/record/arbustum/committers", json={"uid": "gone"})).status_code == 200
    assert (await secretary.delete("/api/roster/record/arbustum/committers/gone")).status_code == 200

    assert await _person(secretary, "gone") == {**NOTHING, "uid": "gone"}


async def test_an_account_the_record_never_named_is_answered_with_nothing(
    authenticated_client, directory_fake: DirectoryFake
) -> None:
    directory_fake.add("newcomer", "New Comer")

    assert await _person(await authenticated_client("jorn"), "newcomer") == {**NOTHING, "uid": "newcomer"}


def _served_by(app: Any, rule: str) -> str | None:
    """The endpoint serving `rule`: asked of the map, since the blueprints' catch-alls answer a path with
    no route of its own 404 - and the API's 403 without a session - just as the route would."""
    return next((r.endpoint for r in app.url_map.iter_rules() if r.rule == rule), None)


async def test_a_uid_nobody_knows_is_404_and_so_is_the_vacancy(authenticated_client) -> None:
    # the vacancy recorded first, so that it is refused for being the vacancy and not for being unknown
    await _changed(lambda roster: setattr(roster.bodies["treasurer"], "holder", VACANT), "treasurer", "vacant")
    client = await authenticated_client("jorn")

    for uid in ("nosuchperson", VACANT):
        response = await client.get(f"/api/roster/people/{uid}")
        assert response.status_code == 404
        # the route's own refusal, not the catch-all's
        assert f"the roster and the directory know nobody '{uid}'" in await response.get_data(as_text=True)


async def test_the_404_repeats_the_uid_as_text_and_never_as_html(authenticated_client) -> None:
    response = await (await authenticated_client("jorn")).get("/api/roster/people/<b>nobody")

    assert response.status_code == 404
    assert response.content_type.startswith("text/plain")
    assert "know nobody '<b>nobody'" in await response.get_data(as_text=True)


@pytest.mark.parametrize("cause", ["not-read", "nothing-answers"])
async def test_where_the_directory_cannot_be_asked_only_somebody_the_record_names_is_answered(
    authenticated_client, directory_fake: DirectoryFake, monkeypatch, cause
) -> None:
    """Somebody the record names is answered without asking the directory. Anybody else is 503 and not 404:
    the directory cannot say that they are nobody - whether it has not read LDAP yet or does not answer -
    and a 404 would say it."""
    client = await authenticated_client("jorn")
    if cause == "not-read":
        directory_fake.not_read()
    else:
        monkeypatch.setattr(config.get().directory, "url", nowhere())

    unknown = await client.get("/api/roster/people/nosuchperson")

    assert (await client.get("/api/roster/people/bt")).status_code == 200
    assert unknown.status_code == 503
    assert "the directory cannot be asked now: try again" in await unknown.get_data(as_text=True)


async def test_where_the_directory_refuses_the_roster_only_somebody_the_record_names_is_answered(
    authenticated_client, monkeypatch, caplog
) -> None:
    """A refusal - the directory cannot check the roster's JWT, say - cannot say a uid is nobody either: 503 and not
    a bare 500. It is a deployment error, and not "try again", nor said to be a directory that cannot be asked."""

    async def refused(_uid: str) -> None:
        raise service_http.RefusedError(401, "Unauthorized")

    monkeypatch.setattr(directory, "find", refused)
    client = await authenticated_client("jorn")

    # a newline in the uid, which the log must not take as the start of a line of its own
    with caplog.at_level(logging.ERROR, logger="app.roster.api.people"):
        unknown = await client.get("/api/roster/people/no%0Aone")

    assert (await client.get("/api/roster/people/bt")).status_code == 200
    said = await unknown.get_data(as_text=True)
    assert unknown.status_code == 503
    assert "the directory refuses the roster" in said
    assert "try again" not in said
    assert "the directory cannot be asked" not in said
    # the deployment's error, which only the log tells: once, and the uid on the one line
    logged = [record.getMessage() for record in caplog.records if record.name == "app.roster.api.people"]
    assert len(logged) == 1
    assert "refuses to say who 'no\\none' is" in logged[0]
    assert "\n" not in logged[0]


@pytest.mark.parametrize("answering", [True, False], ids=["the directory answering", "nothing answering"])
async def test_a_uid_that_is_a_step_up_the_path_is_nobody(authenticated_client, monkeypatch, answering) -> None:
    """`..` is no uid, and no request to the directory can name it: 404, whether the directory answers or not."""
    client = await authenticated_client("jorn")
    if not answering:
        monkeypatch.setattr(config.get().directory, "url", nowhere())

    response = await client.get("/api/roster/people/%2E%2E")

    assert response.status_code == 404
    # the route's own 404, and not the catch-all's
    assert "the roster and the directory know nobody '..'" in await response.get_data(as_text=True)


async def test_only_the_directory_not_answering_is_said_to_be_the_directory_s(
    authenticated_client, monkeypatch
) -> None:
    """A service the record is read from that does not answer is not the directory, and the 503 that names the
    directory is not answered for it: the API's own 503 for a service the roster asks is (`app/api/__init__.py`)."""

    async def unread() -> list[Body]:
        raise service_http.UnavailableError("the record cannot be read")

    monkeypatch.setattr(person, "bodies", unread)
    client = await authenticated_client("jorn")

    response = await client.get("/api/roster/people/nosuchperson")

    said = await response.get_data(as_text=True)
    assert "the directory cannot be asked" not in said
    assert (response.status_code, said) == (503, "a service the roster asks cannot answer just now: try again")


async def test_without_a_session_nothing_is_answered(running_app) -> None:
    """403, which is what the API answers every request with no session (`asfauthz.quart.api`)."""
    response = await running_app.test_client().get("/api/roster/people/bt")

    assert _served_by(running_app, "/api/roster/people/<uid>") == "api.roster_person"
    assert response.status_code == 403
    assert "bt" not in await response.get_data(as_text=True)
