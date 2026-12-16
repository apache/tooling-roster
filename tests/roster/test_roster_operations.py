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

"""What an admin does to the roster by hand, as the roster's routes (`app/roster/api/operations.py`): for an admin,
and for BAT core asking for one from its admin pages, which name who the change is by."""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from asfauthz.quart import service_callers
from asfauthz.service_identity import AGENDA, ROSTER, sign, tokens

from app import config
from app.roster import files, line_import, store
from tests.fakes.serving import answering, nowhere


def _as_bat_core() -> dict[str, str]:
    return {"Authorization": f"Bearer {sign(service_callers.ring(AGENDA), ROSTER)}"}


@pytest.fixture
async def bat_core(running_app, monkeypatch: pytest.MonkeyPatch):
    """BAT core at `agenda.url`, publishing the keys `_as_bat_core` signs with, which the roster checks its JWT
    against; and a client to ask the roster with no session, as BAT core does."""
    async with running_app.app_context():
        _as_bat_core()  # a key to publish: the ring makes its first when it first signs
        keys = tokens.jwks(service_callers.ring(AGENDA))
    async with answering({tokens.JWKS_PATH: (200, keys)}) as url:
        monkeypatch.setattr(config.get().agenda, "url", url)
        yield running_app.test_client()


@pytest.fixture
def provenance(monkeypatch: pytest.MonkeyPatch) -> list[store.Provenance]:
    """Who each save of the roster's files was by, rather than made."""
    found: list[store.Provenance] = []

    async def save(_roster: Any, _changes: Any, by: store.Provenance, **_kwargs: Any) -> None:
        found.append(by)

    monkeypatch.setattr(files, "save", save)
    return found


@pytest.fixture
def a_line_to_set(monkeypatch: pytest.MonkeyPatch) -> None:
    """The import finds one line to set, so that it saves."""
    real = line_import.fill

    def fill(bodies: Any, decisions: Any) -> line_import.Imported:
        found = real(bodies, decisions)
        change = store.Change("w3crelations", "reports to the president")
        return line_import.Imported(rows=found.rows, changes=[change])

    monkeypatch.setattr(line_import, "fill", fill)


async def test_the_diff_of_a_file_is_the_last_round_trip_s(running_app, authenticated_client, monkeypatch) -> None:
    """The round trip is module state, which a test before this one on the worker may have left: each is set here, and
    put back after."""
    admin = await authenticated_client("halldor", roles="admin")
    monkeypatch.setattr(files._STATUS, "last", None)

    before = await admin.get("/api/roster/drift?file=CI_TXT")
    last = files.Drift(
        checked_at=datetime.datetime(2025, 4, 1, 11, tzinfo=datetime.UTC), differences={"CI_TXT": ["-a", "+b"]}
    )
    monkeypatch.setattr(files._STATUS, "last", last)
    after = await admin.get("/api/roster/drift?file=CI_TXT")
    other = await admin.get("/api/roster/drift?file=CI_YAML")
    unknown = await admin.get("/api/roster/drift?file=members.txt")

    assert await before.get_json() == {"checked_at": None, "lines": []}
    assert await after.get_json() == {"checked_at": "2025-04-01T11:00:00+00:00", "lines": ["-a", "+b"]}
    assert after.headers["Cache-Control"] == "no-store", "committee-info is private"
    assert await other.get_json() == {"checked_at": "2025-04-01T11:00:00+00:00", "lines": []}
    assert unknown.status_code == 400


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/roster/drift?file=CI_TXT"),
        ("POST", "/api/roster/reseed"),
        ("POST", "/api/roster/import-reporter"),
        ("GET", "/api/roster/reporting-lines"),
        ("POST", "/api/roster/import-reporting-lines"),
    ],
)
async def test_each_is_an_admin_s(running_app, authenticated_client, method: str, path: str) -> None:
    secretary = await authenticated_client("dle", roles="secretary")

    assert (await secretary.open(path, method=method)).status_code == 403


async def test_reading_the_files_again_is_refused_once_the_roster_is_of_record(
    running_app, authenticated_client, monkeypatch
) -> None:
    admin = await authenticated_client("halldor", roles="admin")

    read = await admin.post("/api/roster/reseed")
    monkeypatch.setattr(config.get().roster, "of_record", True)
    refused = await admin.post("/api/roster/reseed")

    assert await read.get_json() == {"round_trips": True}
    assert refused.status_code == 409
    assert "the roster is of record" in await refused.get_data(as_text=True)


@pytest.fixture
def reporter_has_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    """reporter.apache.org is not asked from a test: an answer with nothing in it imports nothing, and saves all the
    same, so that who it is by is recorded."""
    from app.roster import reporter

    async def nothing() -> tuple[dict[str, Any], dict[str, Any]]:
        return {}, {}

    monkeypatch.setattr(reporter, "fetch", nothing)


@pytest.mark.parametrize("path", ["/api/roster/import-reporting-lines", "/api/roster/import-reporter"])
async def test_an_import_is_by_the_admin_signed_in_or_whom_bat_core_names(
    running_app,
    authenticated_client,
    provenance,
    bat_core,
    a_line_to_set,
    reporter_has_nothing,
    board_records_fake,
    monkeypatch,
    path: str,
) -> None:
    """Only BAT core's JWT may name somebody else: an admin's request that names one is by that admin all the same.
    The board records answer, with nothing decided."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    admin = await authenticated_client("halldor", roles="admin")

    await admin.post(path, json={"by": "somebody-else"})
    await bat_core.post(path, json={"by": "halldor"}, headers=_as_bat_core())
    await bat_core.post(path, headers=_as_bat_core())

    assert [(each.source, each.by) for each in provenance] == [
        ("import", "halldor"),
        ("import", "halldor"),
        ("import", None),
    ]


async def test_a_feed_that_cannot_be_asked_is_503_of_the_reporting_lines(
    running_app, authenticated_client, monkeypatch
):
    monkeypatch.setattr(config.get().board_records, "url", nowhere())
    admin = await authenticated_client("halldor", roles="admin")

    answer = await admin.get("/api/roster/reporting-lines")

    assert answer.status_code == 503
    assert "the board records cannot be asked now" in await answer.get_data(as_text=True)


async def test_bat_core_naming_by_as_anything_but_a_uid_is_refused(bat_core, provenance, a_line_to_set) -> None:
    answer = await bat_core.post("/api/roster/import-reporting-lines", json={"by": 42}, headers=_as_bat_core())

    assert answer.status_code == 400
    assert provenance == []
