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

"""Who holds the roles the roster's routes check, where the roster runs on its own (`app.tasks`): not from BAT
core's roster, which a roster apart has not got, but as BAT gives the same roles. ADMIN is a member of LDAP's
`cn=infrastructure-root` or `cn=tooling`, as the directory answers them; SECRETARY holds the Secretary's or the
Assistant Secretary's office among the roster's own current bodies - its record once it is of record, the files until
then; and anybody with an account the directory knows is known, holding neither. `app.access` registers them with
asfauthz, beside the roles the test login grants.

The roles are read with `refresh`, not at each check: a check is synchronous, and a role is a request to the
directory. `app.tasks` reads them at its start, every hour, after each change to the roster or committee-info it hears
of, and again a minute after a reading that left a part unread (`stale`). A part that cannot be read keeps what was
read last. Until the accounts and the admins have been read once, a check raises `RolesUnreadError`, a 503: the roster
cannot say who anybody is, and a refusal would say that they may not.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import Any, Final

from asfauthz.quart.service_http import RefusedError, UnavailableError
from asfauthz.roles import Holding, Role, Roles

from app.directory import client as directory
from app.roster import bodies
from app.roster.record import VACANT

_LOGGER: Final = logging.getLogger(__name__)

GIVEN: Final[tuple[Role, ...]] = (Role.SECRETARY, Role.ADMIN)
"""The roles the roster gives."""

SECRETARY_OFFICES: Final[frozenset[str]] = frozenset({"Secretary", "Assistant Secretary"})
"""The offices whose holders hold the Secretary's role."""


class RolesUnreadError(UnavailableError):
    """A check before the roster has read from the directory, even once, who has an account and who is an admin: it
    cannot say whether anybody is somebody, or may do what only an admin may. An `UnavailableError`, so a route answers
    it 503."""

    def __init__(self) -> None:
        super().__init__(
            "the roster has not been able to read from the directory who has an account and who is an admin"
        )


@dataclasses.dataclass
class _Read:
    admins: frozenset[str] | None = None
    """None until the admin groups are first read."""
    secretaries: frozenset[str] = frozenset()
    """Read from the roster's own files, which an instance without any never reads: empty, and nobody waits for it."""
    known: frozenset[str] | None = None
    """None until the accounts are first read."""
    unanswered: bool = False
    """Whether the directory did not answer for a part at the last reading, which a reading soon may put right - not
    a refusal, which only the deployment can."""


_READ: Final = _Read()


def secretaries_in(current: dict[str, Any]) -> frozenset[str]:
    """The holders of the Secretary's offices among the current bodies (`bodies.Current.document`), but the
    vacancy."""
    return frozenset(
        holder
        for body in current["bodies"]
        if body["name"] in SECRETARY_OFFICES and (holder := body.get("holder")) and holder != VACANT
    )


async def refresh() -> None:
    """Read the admins and the accounts from the directory, and the Secretaries from the roster's own bodies, again.
    A part that cannot be read keeps what was read last, and is logged: a check goes on answering from it rather
    than refusing everybody."""
    unanswered = False
    try:
        members: set[str] = set()
        for group in directory.ADMIN_GROUPS:
            members.update(await directory.group_members(group))
        _READ.admins = frozenset(members)
    except (UnavailableError, RefusedError) as error:
        _logged("the admins", error)
        unanswered = unanswered or isinstance(error, UnavailableError)
    try:
        _READ.known = frozenset(await directory.known())
    except (UnavailableError, RefusedError) as error:
        _logged("the accounts", error)
        unanswered = unanswered or isinstance(error, UnavailableError)
    try:
        _READ.secretaries = secretaries_in((await bodies.current()).document())
    except bodies.READING_ERRORS as error:
        _LOGGER.warning("roster: the Secretaries were not read again: %s: %s", type(error).__name__, error)
    _READ.unanswered = unanswered


def stale() -> bool:
    """Whether to read the roles again soon (`app.tasks`): the directory did not answer for a part at the last
    reading, or the accounts or the admins have never been read - every check is a 503 until they are. Not for a
    refusal once they have been read, nor for files that cannot be read: the hourly reading is soon enough for those."""
    return _READ.unanswered or _READ.known is None or _READ.admins is None


def _logged(what: str, error: UnavailableError | RefusedError) -> None:
    # a refusal is a deployment's error - the directory does not take the roster's JWT - and no directory that will
    # answer next time, as `service_http.RefusedError` says
    level = logging.ERROR if isinstance(error, RefusedError) else logging.WARNING
    _LOGGER.log(level, "roster: %s were not read again: %s: %s", what, type(error).__name__, error)


def secretaries_read() -> int:
    """How many hold the Secretary's role as last read, for the server status page."""
    return len(_READ.secretaries)


class RosterSource:
    """Answers at each check from what `refresh` read last."""

    def holding(self, uid: str) -> Holding | None:
        """What `uid` holds, or None for nobody. `RolesUnreadError` until the accounts and the admins have been read
        once."""
        if _READ.known is None or _READ.admins is None:
            raise RolesUnreadError
        held = {role for role, uids in ((Role.ADMIN, _READ.admins), (Role.SECRETARY, _READ.secretaries)) if uid in uids}
        return Holding(roles=frozenset(held)) if held or uid in _READ.known else None


def roles() -> Roles:
    return Roles(RosterSource())
