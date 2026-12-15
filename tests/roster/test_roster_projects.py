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

"""The roster's public list of the projects a person may name on an ICLA (`app.roster.api.projects`)."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import TYPE_CHECKING, Any

import pytest

from app.roster import bodies, podlings
from app.roster import working_copy as working_copy_files
from app.roster.api import projects as roster_projects
from app.roster.record import Kind
from app.roster.working_copy import File

if TYPE_CHECKING:
    import pathlib
    from collections.abc import AsyncIterator


@pytest.fixture(autouse=True)
async def _nothing_kept() -> AsyncIterator[None]:
    """The list is kept between requests, so between tests too: none starts or leaves one behind."""
    await roster_projects.forget()
    yield
    await roster_projects.forget()


async def _register_with(monkeypatch: Any, *extra: podlings.Podling) -> None:
    """The register as the roster reads it, with `extra` podlings in it."""
    found = await podlings.register(update=False)
    assert found is not None, "the fixture has a register"

    async def register(update: bool = True) -> list[podlings.Podling]:
        return [*found, *extra]

    monkeypatch.setattr(podlings, "register", register)


async def test_the_projects_are_read_without_signing_in_and_name_every_pmc_and_incubating_podling(running_app) -> None:
    """A candidate filling in an ICLA has no account, and the form that offers the list reads it for them."""
    response = await running_app.test_client().get("/api/roster/projects")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=3600"
    projects = await response.get_json()
    assert {"id": "arbustum", "name": "Arbustum", "kind": "pmc"} in projects
    assert {"id": "foo", "name": "Foo", "kind": "podling"} in projects
    assert "oldgrad" not in {p["id"] for p in projects}, "a podling that graduated is no podling"
    async with running_app.app_context():
        listed = {body.id for body, _ in await bodies.listed_by_record_id() if body.kind == Kind.PMC}
    assert {p["id"] for p in projects if p["kind"] == "pmc"} == listed


async def test_the_projects_name_no_body_that_is_not_a_pmc_and_no_person(running_app) -> None:
    projects = await (await running_app.test_client().get("/api/roster/projects")).get_json()
    async with running_app.app_context():
        others = {body.id for body, _ in await bodies.listed_by_record_id() if body.kind != Kind.PMC}

    assert others, "section 1 lists a board committee, an office or a President's committee"
    assert not others & {p["id"] for p in projects}
    assert {key for p in projects for key in p} == {"id", "name", "kind"}


async def test_the_projects_are_in_name_order_whatever_the_case(running_app, monkeypatch) -> None:
    async with running_app.app_context():
        found = await podlings.register(update=False)
    assert found is not None
    lowercase = dataclasses.replace(found[0], id="ctakes", name="cTAKES", status="current")
    async with running_app.app_context():
        await _register_with(monkeypatch, lowercase)

    names = [p["name"] for p in await (await running_app.test_client().get("/api/roster/projects")).get_json()]

    assert names.index("cTAKES") < names.index("Foo"), names


async def test_a_podling_section_1_already_lists_as_a_pmc_is_listed_once(running_app, monkeypatch) -> None:
    async with running_app.app_context():
        found = await podlings.register(update=False)
        assert found is not None
        await _register_with(
            monkeypatch, dataclasses.replace(found[0], id="arbustum", name="Arbustum", status="current")
        )

    projects = await (await running_app.test_client().get("/api/roster/projects")).get_json()

    assert [p["kind"] for p in projects if p["id"] == "arbustum"] == ["pmc"]


async def test_with_no_register_read_the_list_is_not_served_or_cached(running_app, monkeypatch) -> None:
    """A partial list cached for an hour would replace the whole one a reader had."""

    async def unread(update: bool = True) -> None:
        return None

    monkeypatch.setattr(podlings, "register", unread)

    response = await running_app.test_client().get("/api/roster/projects")

    assert (response.status_code, response.headers["Cache-Control"]) == (503, "no-store")


async def test_with_committee_info_the_roster_refuses_the_list_is_not_served(running_app, monkeypatch) -> None:
    from app.roster.committee_info import ReadingError

    async def refused() -> list:
        raise ReadingError("two rows that are one body")

    monkeypatch.setattr(bodies, "listed_by_record_id", refused)

    response = await running_app.test_client().get("/api/roster/projects")

    assert (response.status_code, response.headers["Cache-Control"]) == (503, "no-store")


def _committee_info_copy(
    working_copy: pathlib.Path, txt: tuple[str, str] = ("", ""), yaml: tuple[str, str] = ("", "")
) -> None:
    """The roster's working copy of committee-info.txt and .yaml, each with one replacement made - asserted to be
    there, so that a fixture edit cannot make the test pass by changing nothing."""
    board = working_copy / "committers" / "board"
    for file, (old, new) in ((File.CI_TXT, txt), (File.CI_YAML, yaml)):
        path = board / file.value
        text = path.read_text(encoding="utf-8")
        assert old in text, f"{old!r} is no longer in the fixture's {file.value}"
        if old:
            path.write_text(text.replace(old, new), encoding="utf-8")


async def test_a_pmc_is_served_under_the_id_committee_info_yaml_keeps_it_by(running_app, working_copy) -> None:
    """Not the slug of its name: the id the roster's record keeps, which does not change at the flip."""
    _committee_info_copy(working_copy, yaml=("  arbustum:\n    :name: Arbustum\n", "  shrubs:\n    :name: Arbustum\n"))

    projects = await (await running_app.test_client().get("/api/roster/projects")).get_json()

    assert {"id": "shrubs", "name": "Arbustum", "kind": "pmc"} in projects
    assert "arbustum" not in {p["id"] for p in projects}


async def test_a_directors_row_without_a_uid_takes_nothing_down(running_app, working_copy) -> None:
    """The directors table says nothing about which projects exist."""
    _committee_info_copy(working_copy, txt=("Jessica Orn (jorn)\n", "Jessica Orn\n"))

    response = await running_app.test_client().get("/api/roster/projects")

    assert response.status_code == 200
    assert {"id": "arbustum", "name": "Arbustum", "kind": "pmc"} in await response.get_json()


async def test_a_pmc_section_1_lists_is_served_whatever_the_yaml_says_of_it(running_app, working_copy) -> None:
    """Section 1 says which projects exist; the yaml gives their ids and nothing else."""
    _committee_info_copy(working_copy, yaml=("    :name: Arbustum\n", "    :name: Arbustum\n    :retired: 2025-01\n"))

    projects = await (await running_app.test_client().get("/api/roster/projects")).get_json()

    assert {"id": "arbustum", "name": "Arbustum", "kind": "pmc"} in projects


async def test_a_yaml_that_names_no_committee_is_a_503_not_slugs_for_ids(running_app, working_copy) -> None:
    """Read without the yaml, a PMC whose yaml id is not the slug of its name would be served under an id
    its record does not keep."""
    yaml_text = (working_copy / "committers" / "board" / File.CI_YAML.value).read_text(encoding="utf-8")
    _committee_info_copy(working_copy, yaml=(yaml_text, "not what the file looks like\n"))

    response = await running_app.test_client().get("/api/roster/projects")

    assert response.status_code == 503


async def test_a_yaml_with_its_sections_but_no_entries_is_a_503_too(running_app, monkeypatch) -> None:
    from app.committee_info_file.model import CommitteeInfoYaml

    files = working_copy_files.get()
    real = files.load_ci

    async def hollow() -> tuple[Any, CommitteeInfoYaml]:
        ci_txt, _ = await real()
        return ci_txt, CommitteeInfoYaml(data={":cttees": {}, ":tlps": {}})

    monkeypatch.setattr(files, "load_ci", hollow)

    response = await running_app.test_client().get("/api/roster/projects")

    assert response.status_code == 503


async def test_any_failure_is_a_503_that_says_nothing_of_it(running_app, monkeypatch) -> None:
    """What an exception says is not for somebody with no session to read."""

    async def broken() -> list:
        raise KeyError("/srv/secret/path/committee-info.txt section 9")

    monkeypatch.setattr(bodies, "listed_by_record_id", broken)

    response = await running_app.test_client().get("/api/roster/projects")

    assert response.status_code == 503
    assert "secret" not in await response.get_data(as_text=True)


def _counted(monkeypatch: Any, fails: list[bool], pause: float = 0.0) -> list[None]:
    """`bodies.listed_by_record_id`, counting its calls, and raising while `fails[0]` is set."""
    calls: list[None] = []
    real = bodies.listed_by_record_id

    async def counted() -> list:
        calls.append(None)
        await asyncio.sleep(pause)
        if fails[0]:
            raise KeyError("unreadable")
        return await real()

    monkeypatch.setattr(bodies, "listed_by_record_id", counted)
    return calls


async def _settled() -> None:
    """The read a request started and did not wait for, finished."""
    reading = roster_projects._KEPT.reading
    if reading is not None:
        await reading


def _a_minute_on() -> None:
    """A fixed minute and a second, not `_FRESH_FOR`: a window that never closed would move with it."""
    assert roster_projects._KEPT.read_at is not None
    roster_projects._KEPT.read_at -= 61.0


async def test_the_files_are_read_once_a_minute_and_not_once_a_request(running_app, monkeypatch) -> None:
    calls = _counted(monkeypatch, [False])
    client = running_app.test_client()

    for _ in range(3):
        assert (await client.get("/api/roster/projects")).status_code == 200
    assert len(calls) == 1

    _a_minute_on()
    assert (await client.get("/api/roster/projects")).status_code == 200
    await _settled()
    assert len(calls) == 2


async def test_a_failed_read_is_kept_for_the_minute_too(running_app, monkeypatch) -> None:
    """Or anybody, with no session, could have both files read and a traceback logged as often as they like."""
    calls = _counted(monkeypatch, [True])
    client = running_app.test_client()

    statuses = [(await client.get("/api/roster/projects")).status_code for _ in range(5)]

    assert (statuses, len(calls)) == ([503] * 5, 1)


async def test_a_failed_read_serves_the_list_read_before_it(running_app, monkeypatch) -> None:
    fails = [False]
    _counted(monkeypatch, fails)
    client = running_app.test_client()
    before = await (await client.get("/api/roster/projects")).get_json()

    fails[0] = True
    _a_minute_on()
    response = await client.get("/api/roster/projects")

    assert (response.status_code, await response.get_json()) == (200, before)


async def test_requests_that_arrive_together_read_the_files_once(running_app, monkeypatch) -> None:
    calls = _counted(monkeypatch, [False], pause=0.05)
    client = running_app.test_client()

    responses = await asyncio.gather(*(client.get("/api/roster/projects") for _ in range(5)))

    assert ([r.status_code for r in responses], len(calls)) == ([200] * 5, 1)


async def test_a_request_that_goes_away_does_not_take_the_read_with_it(running_app, monkeypatch) -> None:
    """Or one caller hanging up each minute would keep the list from being read at all. Quart cancels the
    handler of a request whose client has gone, which is what is cancelled here: the test client's own
    request, cancelled, does not reach it."""
    calls = _counted(monkeypatch, [False], pause=0.2)
    client = running_app.test_client()

    gone = asyncio.ensure_future(roster_projects._current())
    await asyncio.sleep(0.05)
    gone.cancel()
    response = await client.get("/api/roster/projects")

    assert (response.status_code, len(calls)) == (200, 1)


def _hung(monkeypatch: Any) -> asyncio.Event:
    """`bodies.listed_by_record_id` waiting until the event is set, as a read that hung would for good."""
    released = asyncio.Event()
    real = bodies.listed_by_record_id

    async def hung() -> list:
        await released.wait()
        return await real()

    monkeypatch.setattr(bodies, "listed_by_record_id", hung)
    return released


async def test_with_no_list_kept_a_request_waits_for_a_hung_read_only_a_while(running_app, monkeypatch) -> None:
    _hung(monkeypatch)
    monkeypatch.setattr(roster_projects, "_WAIT_FOR", 0.1)

    response = await asyncio.wait_for(running_app.test_client().get("/api/roster/projects"), 5)

    assert response.status_code == 503


async def test_with_a_list_kept_a_request_does_not_wait_for_a_read_at_all(running_app, monkeypatch) -> None:
    client = running_app.test_client()
    before = await (await client.get("/api/roster/projects")).get_json()
    _hung(monkeypatch)

    _a_minute_on()
    response = await asyncio.wait_for(client.get("/api/roster/projects"), 5)

    assert (response.status_code, await response.get_json()) == (200, before)


async def test_a_read_that_hangs_is_given_up_and_the_next_one_reads(running_app, monkeypatch) -> None:
    released = _hung(monkeypatch)
    read_for = roster_projects._READ_FOR
    monkeypatch.setattr(roster_projects, "_READ_FOR", 0.1)
    client = running_app.test_client()

    assert (await asyncio.wait_for(client.get("/api/roster/projects"), 5)).status_code == 503

    released.set()
    # the next read is a real one, and on a loaded machine a real read takes longer than the 0.1s above
    monkeypatch.setattr(roster_projects, "_READ_FOR", read_for)
    _a_minute_on()
    assert (await client.get("/api/roster/projects")).status_code == 200


async def test_a_list_an_hour_old_is_not_served_through_a_failed_read(running_app, monkeypatch) -> None:
    """Nobody can read the files again; the list stops being handed out as current."""
    fails = [False]
    _counted(monkeypatch, fails)
    client = running_app.test_client()
    assert (await client.get("/api/roster/projects")).status_code == 200

    fails[0] = True
    _a_minute_on()
    roster_projects._KEPT.good_at -= 3601.0
    response = await client.get("/api/roster/projects")

    assert response.status_code == 503


async def test_a_list_read_a_while_ago_is_kept_by_a_reader_only_for_what_is_left_of_its_hour(
    running_app, monkeypatch
) -> None:
    """Or a list served late in its hour, at a full hour's max-age, would be kept for most of another."""
    client = running_app.test_client()
    assert (await client.get("/api/roster/projects")).headers["Cache-Control"] == "public, max-age=3600"

    roster_projects._KEPT.good_at -= 3000.0
    response = await client.get("/api/roster/projects")

    max_age = int(response.headers["Cache-Control"].removeprefix("public, max-age="))
    assert 590 <= max_age <= 600, response.headers["Cache-Control"]
