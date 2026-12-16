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
"""Before the roster has read from the directory, even once, who has an account and who is an admin
(`app.roster.roles`): a check of who the reader is answers 503 and says so, not the 403 of somebody who may not; a
page that needs no role still shows; and the roles are read again within a minute
(`app.tasks.read_stale_roles_again`)."""

from __future__ import annotations

import asyncio

import pytest

from app import tasks
from app.roster import roles

UNREAD = "the roster has not been able to read from the directory who has an account and who is an admin"


@pytest.fixture
def unread(monkeypatch) -> None:
    """Nothing read, and nothing read at startup either: the directory has not answered yet."""

    async def not_answered() -> None:
        return None

    monkeypatch.setattr(roles, "_READ", roles._Read())
    monkeypatch.setattr(roles, "refresh", not_answered)


async def test_a_route_that_asks_who_the_reader_is_answers_503_and_says_why(unread, authenticated_client) -> None:
    client = await authenticated_client("dle")

    response = await client.get("/api/roster/drift?file=CI_TXT")

    said = await response.get_data(as_text=True)
    assert (response.status_code, said) == (503, UNREAD)


async def test_an_admin_is_not_refused_while_the_admins_are_unread(monkeypatch, authenticated_client) -> None:
    """The accounts read and the admin groups not: whoever asks an admin's route might be one, and is answered 503,
    not told they may not."""

    async def not_answered() -> None:
        return None

    monkeypatch.setattr(roles, "_READ", roles._Read(known=frozenset({"dle"})))
    monkeypatch.setattr(roles, "refresh", not_answered)
    client = await authenticated_client("dle")

    response = await client.get("/api/roster/drift?file=CI_TXT")

    assert (response.status_code, await response.get_data(as_text=True)) == (503, UNREAD)


async def test_a_page_that_needs_a_role_is_the_house_503(unread, authenticated_client) -> None:
    """The admin pages, a blueprint of their own inside the pages', whose guard asks who the reader is."""
    client = await authenticated_client("dle")

    response = await client.get("/admin/server-status")

    page = await response.get_data(as_text=True)
    assert response.status_code == 503
    assert 'data-testid="error-message"' in page
    assert UNREAD in page


async def test_a_page_that_needs_no_role_still_shows(unread, authenticated_client) -> None:
    """Every page asks the reader's roles for its frame (`app.webapp`'s context processor): until they are read they
    are none, and the page is drawn - here the house 404, which reads nothing else."""
    client = await authenticated_client("dle")

    response = await client.get("/zz-no-such-page")

    page = await response.get_data(as_text=True)
    assert response.status_code == 404
    assert "dle" in page, "drawn for the reader signed in"


async def test_the_roles_the_test_login_names_stand_by_themselves(unread, authenticated_client) -> None:
    """The end-to-end harness signs in with the roles it wants, whether the directory was read or not."""
    client = await authenticated_client("dle", "admin")

    response = await client.get("/admin/server-status")

    assert response.status_code == 200


@pytest.mark.parametrize(("stale", "read"), [(True, True), (False, False)], ids=["stale", "fresh"])
async def test_the_roles_are_read_again_soon_only_while_a_part_is_unread(monkeypatch, stale, read) -> None:
    readings: list[None] = []

    async def refresh() -> None:
        readings.append(None)

    monkeypatch.setattr(tasks, "STALE_ROLES_SECONDS", 0)
    monkeypatch.setattr(roles, "refresh", refresh)
    monkeypatch.setattr(roles, "stale", lambda: stale)

    looping = asyncio.ensure_future(tasks.read_stale_roles_again())
    await asyncio.sleep(0.05)
    looping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await looping

    assert bool(readings) is read


async def test_a_reading_that_fails_as_nothing_expected_does_not_end_the_ones_after_it(monkeypatch) -> None:
    readings: list[None] = []

    async def refresh() -> None:
        readings.append(None)
        if len(readings) == 1:
            raise RuntimeError("the roster's working copy is not in use yet")

    monkeypatch.setattr(tasks, "STALE_ROLES_SECONDS", 0)
    monkeypatch.setattr(roles, "refresh", refresh)
    monkeypatch.setattr(roles, "stale", lambda: True)

    looping = asyncio.ensure_future(tasks.read_stale_roles_again())
    await asyncio.sleep(0.05)
    looping.cancel()
    with pytest.raises(asyncio.CancelledError):
        await looping

    assert len(readings) > 1
