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

"""Who is signed in to the pages, and the one source of roles that the pages and the API both ask.

Roles are those the roster reads itself (`app.roster.roles`), asked at each request and never stored on the
session: a uid that leaves `cn=tooling` loses the role at the roster's next reading rather than when the cookie
expires. `roles` is what the app registers with `asfauthz.quart.access.serve_roles`, so the API's `require_role` and
the pages' ask the same thing. The one exception is the end-to-end harness, whose test login names the roles it wants
(see `e2e_login` in app/client/routes.py) - honoured only while ROSTER_E2E is set, which no deployed instance sets.
"""

from __future__ import annotations

import dataclasses
import os
from typing import TYPE_CHECKING

import asfquart
import asfquart.session
import quart
from asfauthz.quart import access as authz_access
from asfauthz.quart.session import get_dropped_roles
from asfauthz.roles import Holding, Roles
from asfquart.auth import AuthenticationFailed, Requirements
from asfquart.base import ASFQuartException

from app.models.role import Role
from app.roster import roles as roster_roles

if TYPE_CHECKING:
    from collections.abc import Sequence

E2E_ROLES_KEY = "e2e_roles"
"""Where the test login keeps the roles it was asked for, in the session's metadata."""


def e2e_enabled() -> bool:
    """Whether the dev-only routes and the roles the test login grants are live."""
    return os.environ.get("ROSTER_E2E") == "1"


def _granted_by_the_test_login(uid: str) -> frozenset[Role]:
    """The roles the session of this request was given by the test login, where it is `uid`'s session: read from the
    session itself, as asfauthz reads the roles a session dropped, so that one login cannot lend its roles to another
    login of the same uid. None but the roles the roster gives."""
    if not e2e_enabled() or not quart.has_request_context():
        return frozenset()
    raw = quart.session.get(asfquart.APP.app_id)  # pyright: ignore [reportAttributeAccessIssue]
    if not raw or raw.get("uid") != uid:
        return frozenset()
    names = (raw.get("metadata") or {}).get(E2E_ROLES_KEY, [])
    return frozenset(Role(name) for name in names if name in roster_roles.GIVEN)


class _Source:
    """The roster's roles, and the test login's beside them."""

    def holding(self, uid: str) -> Holding | None:
        granted = _granted_by_the_test_login(uid)
        if not granted:
            return roster_roles.RosterSource().holding(uid)
        try:
            held = roster_roles.RosterSource().holding(uid)
        except roster_roles.AccountsUnreadError:
            # the roles the test login names stand by themselves, read from the directory or not
            held = None
        return dataclasses.replace(held or Holding(), roles=(held.roles if held else frozenset()) | granted)


def roles() -> Roles:
    return Roles(_Source())


@dataclasses.dataclass(frozen=True)
class User:
    uid: str
    fullname: str
    roles: frozenset[Role]

    def has_role(self, role: Role) -> bool:
        return role in self.roles

    def has_any_role(self, roles: Sequence[Role]) -> bool:
        return any(role in self.roles for role in roles)

    @property
    def sorted_roles(self) -> list[str]:
        """The roles in the order the enum declares them, for a page to list."""
        return [str(role) for role in Role if role in self.roles]


async def current_user() -> User | None:
    try:
        client_session = await asfquart.session.read()
    except ASFQuartException as ex:
        # Credentials asfquart takes no login by are somebody not signed in: a Basic header, since asfquart 0.2
        # leaves Basic off, is a 401, and a scheme it has no login for at all is a 501
        if ex.errorcode not in (401, 501):
            raise
        return None
    # The roster keeps no server-side session store, so what is read is a ClientSession or nothing
    if not isinstance(client_session, asfquart.session.ClientSession):
        return None
    uid = str(client_session.uid)
    # what `require_role` asks: the registered roles, less those this session dropped
    held = authz_access.roles().without(get_dropped_roles())
    try:
        roles = frozenset(role for role in roster_roles.GIVEN if held.holds(uid, role))
    except roster_roles.AccountsUnreadError:
        # a page still shows what needs no role; one that needs a role asks `require_role`, which answers 503
        roles = frozenset()
    return User(uid=uid, fullname=str(client_session.fullname or uid), roles=roles)


async def user_or_abort() -> User:
    """The signed-in user, or a 401 - which asfquart answers by sending the browser to sign in."""
    user = await current_user()
    if user is None:
        raise AuthenticationFailed(Requirements.E_NOT_LOGGED_IN, errorcode=401)
    return user
