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

import asfquart
import pytest
import quart

from app import access
from app.models.role import Role
from tests.fakes.roles import holding


async def _held(app, uid: str, *, session: dict | None = None) -> set[Role]:
    """The roles `access.roles` gives `uid` in a request whose session is `session`."""
    async with app.test_request_context("/"):
        if session is not None:
            quart.session[asfquart.APP.app_id] = session
        held = access.roles()
        return {role for role in Role if held.holds(uid, role)}


def _login(uid: str, roles: list[str], **more) -> dict:
    """A session as the test login writes it (`e2e_login` in app/client/routes.py)."""
    return {"uid": uid, "metadata": {access.E2E_ROLES_KEY: roles}, **more}


@pytest.fixture
def read(monkeypatch) -> None:
    """The roles as the roster read them last: ada the Secretary, bob an admin."""
    holding(monkeypatch, admins=("bob",), secretaries=("ada",))


@pytest.mark.parametrize(("uid", "role"), [("ada", Role.SECRETARY), ("bob", Role.ADMIN)])
async def test_a_uid_the_roster_read_holds_its_role_and_no_other(app, read, uid, role):
    assert await _held(app, uid) == {role}


async def test_a_uid_the_roster_did_not_read_holds_nothing(app, read):
    assert await _held(app, "zed") == set()


async def test_what_the_session_says_of_tooling_and_root_grants_nothing(app, read, monkeypatch):
    """An admin is a member of LDAP's `cn=tooling` or `cn=infrastructure-root`, as the roster reads them from the directory, and not
    whoever the session names a member of the PMC or root."""
    monkeypatch.setenv("ROSTER_E2E", "1")
    assert await _held(app, "zed", session={"uid": "zed", "pmcs": ["tooling"], "isRoot": True}) == set()


async def test_the_test_login_grants_nothing_unless_e2e_is_on(app, monkeypatch):
    # zed's account read, and no role: unread, a check of zed raises `roles.RolesUnreadError`
    holding(monkeypatch, known=["zed"])
    monkeypatch.delenv("ROSTER_E2E", raising=False)
    assert await _held(app, "zed", session=_login("zed", ["secretary"])) == set()

    monkeypatch.setenv("ROSTER_E2E", "1")
    assert await _held(app, "zed", session=_login("zed", ["secretary"])) == {Role.SECRETARY}


async def test_the_test_login_grants_its_roles_to_its_own_uid_alone(app, read, monkeypatch):
    monkeypatch.setenv("ROSTER_E2E", "1")

    assert await _held(app, "zed", session=_login("amy", ["admin"])) == set()
    # beside what the roster read, not in place of it
    assert await _held(app, "ada", session=_login("ada", ["admin"])) == {Role.SECRETARY, Role.ADMIN}


async def test_a_name_that_is_not_a_role_the_roster_gives_is_ignored(app, monkeypatch):
    monkeypatch.setenv("ROSTER_E2E", "1")
    assert await _held(app, "zed", session=_login("zed", ["director", "nobody", "admin"])) == {Role.ADMIN}


async def test_outside_a_request_the_test_login_grants_nothing(app, read, monkeypatch):
    """A task asks the roles with no session to read: it gets the roster's alone."""
    monkeypatch.setenv("ROSTER_E2E", "1")
    held = access.roles()
    assert held.holds("ada", Role.SECRETARY) and not held.knows("zed")


async def test_the_pages_view_of_a_reader_drops_what_the_session_dropped(authenticated_client, read, monkeypatch):
    """`current_user` asks what `require_role` asks: the roles less those the session dropped (asfauthz keeps them in
    the session's metadata; nothing here drops one yet)."""
    secretary = await authenticated_client("ada")
    assert (await (await secretary.get("/api/me")).get_json())["roles"] == ["secretary"]

    monkeypatch.setattr(access, "get_dropped_roles", lambda: {Role.SECRETARY})
    assert (await (await secretary.get("/api/me")).get_json())["roles"] == []
