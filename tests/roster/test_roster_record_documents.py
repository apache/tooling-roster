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

"""`GET /api/roster/record?documents=true`: every body's document, as the record holds it - what BAT's client of the
roster reads over HTTP. The index the route answers otherwise stays as it was."""

from __future__ import annotations

import json
import types
from typing import Any

import pytest

from app import config
from app.roster import feed, store
from app.roster import roles as roster_roles
from app.roster.record import Body, Former, Kind, Membership
from tests.fakes import roles

DOCUMENTS = "/api/roster/record?documents=true"

BODIES = {
    # Not in id order, so that an answer sorted by anything but the store's order is told apart.
    "zephyr": Body(
        id="zephyr",
        kind=Kind.PMC,
        name="Zephyr",
        chair="bt",
        established="2019-02",
        pmc=[
            Membership(uid="bt", joined="before-tracking"),
            Membership(uid="gone", joined="2020-01-01", left="2025-06-18"),
        ],
        committers=[Membership(uid="coder")],
        former=[Former(id="breeze", name="Breeze", until="2021-05-19")],
    ),
    "arbustum": Body(id="arbustum", kind=Kind.PMC, name="Arbustum", chair="bt", committers=[]),
    "gallet": Body(id="gallet", kind=Kind.PMC, name="Gallet", retired="2025-07-16", merged_into="zephyr"),
    "treasurer": Body(
        id="treasurer",
        kind=Kind.EXECUTIVE_OFFICE,
        name="Treasurer",
        holder="notinavail",
        reports_to="president",
        reports_to_since="2024-03-20",
    ),
    "fundraising": Body(id="fundraising", kind=Kind.BOARD_COMMITTEE, name="Fundraising", retired="2024-03"),
}


@pytest.fixture(autouse=True)
def _jorn_is_known(app, board_records_fake, monkeypatch) -> None:
    """jorn, who signs in with no role, is somebody the roster knows, and the roles are not read again over that.
    The board records feed answers, with nothing published, for the first read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    roles.holding(monkeypatch, known=["jorn"])

    async def held() -> None:
        pass

    monkeypatch.setattr(roster_roles, "refresh", held)


@pytest.fixture
def record(monkeypatch) -> None:
    async def load() -> Any:
        return types.SimpleNamespace(bodies=BODIES)

    monkeypatch.setattr(store, "load", load)


async def _documents(client: Any) -> list[dict[str, Any]]:
    response = await client.get(DOCUMENTS)
    assert response.status_code == 200, await response.get_data(as_text=True)
    assert response.headers["content-type"] == "application/json"
    return json.loads(await response.get_data(as_text=True))


async def test_the_documents_read_back_are_the_record_s_bodies(authenticated_client, record) -> None:
    answer = await _documents(await authenticated_client("jorn"))

    assert [Body.model_validate(document) for document in answer] == list(BODIES.values())


async def test_the_documents_are_in_the_store_s_order(authenticated_client, record) -> None:
    answer = await _documents(await authenticated_client("jorn"))

    assert [document["id"] for document in answer] == list(BODIES), "as the store loads them, not re-sorted"


async def test_each_document_is_written_as_the_record_writes_it(authenticated_client, record) -> None:
    """The keys as the schema has them, not camel-cased; nothing unset written as null; a day or a month as
    the record holds it. A client ignoring a key it does not know would read a camel-cased `merged_into` as no
    merge at all rather than as an error."""
    answer = await _documents(await authenticated_client("jorn"))

    assert answer == [body.document() for body in BODIES.values()]
    by_id = {document["id"]: document for document in answer}
    assert by_id["gallet"]["merged_into"] == "zephyr"
    assert (by_id["treasurer"]["reports_to"], by_id["treasurer"]["reports_to_since"]) == ("president", "2024-03-20")
    assert "pmc" not in by_id["treasurer"], "an office carries no PMC roster"
    assert by_id["fundraising"]["retired"] == "2024-03", "a month stays a month"
    assert not [key for document in answer for key, value in document.items() if value is None], "absent, not null"


async def test_committers_tracked_and_none_is_not_committers_untracked(authenticated_client, record) -> None:
    answer = await _documents(await authenticated_client("jorn"))

    by_id = {body.id: body for body in (Body.model_validate(document) for document in answer)}
    assert (by_id["arbustum"].committers, by_id["gallet"].committers) == ([], None)


async def test_a_record_never_seeded_answers_no_bodies(authenticated_client) -> None:
    """Asking for the documents is not a write, and seeds nothing."""
    client = await authenticated_client("jorn")
    assert not await store.is_seeded(), "the app does not seed at startup"

    answer = await _documents(client)

    assert answer == []
    assert not await store.is_seeded()


async def test_the_documents_of_the_fixture_record_are_the_stored_bodies(authenticated_client) -> None:
    """The record as the roster seeds it from the fixture, rather than one made for the test. Seeded as the
    roster's read routes seed it, before the documents are asked for."""
    client = await authenticated_client("jorn")
    async with store.LOCK:
        assert await feed.seed_if_needed() is not None, "seeded here, not before"

    found = list((await store.load()).bodies.values())
    answer = await _documents(client)

    assert [Body.model_validate(document) for document in answer] == found
    assert len(found) > 10
    assert [body.id for body in found] == sorted(body.id for body in found), "the store loads by id"


async def test_nobody_signed_in_is_refused_the_documents_as_the_index(running_app) -> None:
    """Refused with 403, as `asfauthz.quart.api.answer_not_authorized` answers."""
    client = running_app.test_client()

    refused = [(await client.get(url)).status_code for url in (DOCUMENTS, "/api/roster/record")]

    assert refused == [403, 403]


@pytest.mark.parametrize("test_suite", [True, False], ids=["in-the-tests", "outside-them"])
async def test_every_other_form_answers_the_index_as_before(authenticated_client, monkeypatch, test_suite) -> None:
    client = await authenticated_client("jorn")
    if not test_suite:
        monkeypatch.delenv("ROSTER_E2E")

    index = await client.get("/api/roster/record")
    body = await index.get_data()
    assert index.status_code == 200
    entries = json.loads(body)
    assert entries and all(set(entry) == {"id", "kind", "name", "current"} for entry in entries)
    for query in ("documents=false", "documents=True", "documents=1", "documents=yes", "documents=", "documents"):
        response = await client.get(f"/api/roster/record?{query}")
        assert (response.status_code, await response.get_data()) == (200, body), query
