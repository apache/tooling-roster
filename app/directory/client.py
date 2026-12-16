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
"""How the roster asks the directory, over HTTP at `directory.url`: who an account is, every account, and who is in
an admin group - nothing else of it. BAT's own client (apache/tooling-agenda, app/directory/client.py), with only the
calls the roster makes, and only their way over HTTP: the directory runs in a process of its own.

A directory that does not answer is `UnavailableError`, the class every client raises for that
(`asfauthz.quart.service_http`), and so is a 503 from a directory that has not read LDAP yet. A route that refuses
the request is `service_http.RefusedError`, which is not one. A request presents a JWT signed as the roster
(`asfauthz.quart.service_callers`), which the directory lets in.

`project_dns` is not a question to the directory at all, but its rule for where a project's group lives, which the
roster's notices name.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Final

import pydantic
from asfauthz.quart.service_http import (
    UnavailableError,  # the same class, caught however the directory was asked
    remote,
)

from app import shape
from app.directory import dns
from app.directory.dns import Pmc

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from asfauthz.quart.service_http import Remote

__all__ = [
    "ADMIN_GROUPS",
    "Person",
    "Pmc",
    "UnavailableError",
    "find",
    "group_members",
    "known",
    "project_dns",
]


@dataclasses.dataclass(frozen=True)
class Person:
    """An account as the directory knows it: the uid, the public name LDAP has, and the addresses."""

    uid: str
    name: str | None
    mail: tuple[str, ...]

    def as_dict(self) -> dict[str, object]:
        return {"uid": self.uid, "name": self.name, "mail": list(self.mail)}


ADMIN_GROUPS: Final[tuple[str, ...]] = ("infrastructure-root", "tooling")
"""The LDAP service groups whose members are the roster's admins (`app.roster.roles`), as they are BAT's. The
directory answers the roster these two alone (apache/tooling-directory#75)."""


def _directory() -> Remote:
    """The directory, at `directory.url`, which the configuration requires."""
    asked = remote("directory")
    if asked is None:
        raise UnavailableError("directory.url is not set")
    return asked


async def known() -> Mapping[str, Person]:
    """`GET /api/directory/people`: every account by uid, in uid order, as the route answers them: of two accounts that
    share an address, `invitations._account_with` finds the one whose uid sorts first. `UnavailableError` (503)
    while the directory has not read LDAP yet."""
    everyone = _answered(_PEOPLE, await _directory().get("api", "directory", "people"))
    return {person.uid: person for person in sorted(everyone, key=lambda person: person.uid)}


async def find(uid: str) -> Person | None:
    """`GET /api/directory/people/<uid>`: the account, or None (404). A uid that cannot be one segment of the route's
    path is None, and not asked (`_not_a_segment`)."""
    if _not_a_segment(uid):
        return None
    answer = await _directory().get("api", "directory", "people", uid, missing_is_none=True)
    return None if answer is None else _answered(_PERSON, answer)


async def group_members(group: str) -> Sequence[str]:
    """`GET /api/directory/groups/<group>/members`: the uids in one of the admin groups (`ADMIN_GROUPS`). `ValueError`
    for any other group, which the directory refuses the roster; `UnavailableError` (503) where there is no LDAP or
    no such group."""
    if group not in ADMIN_GROUPS:
        raise ValueError(f"the roster reads its admins alone: {', '.join(ADMIN_GROUPS)}, not {group!r}")
    return _answered(_UIDS, await _directory().get("api", "directory", "groups", group, "members"))


def project_dns(body: Pmc) -> list[str]:
    """Where a PMC's group may be in LDAP, most likely first (`app.directory.dns.project_dns`): the directory's rule,
    not a question to it."""
    return dns.project_dns(body)


def _not_a_segment(uid: str) -> bool:
    """Whether `uid` cannot be asked as one segment of the route's path: empty, `.` or `..`, which `service_http`
    refuses to send, or with a `/`, which the server decodes into the path of another route (`zed/groups`)."""
    return uid in {"", ".", ".."} or "/" in uid


_PEOPLE: Final = pydantic.TypeAdapter(list[Person])
_PERSON: Final = pydantic.TypeAdapter(Person)
_UIDS: Final = pydantic.TypeAdapter(list[str])


def _answered[T](adapter: pydantic.TypeAdapter[T], answer: object) -> T:
    """What a route answered, as the call answers it; `UnavailableError` where it is not what the route answers, as
    for a body that does not parse (`service_http.outcome`)."""
    try:
        return adapter.validate_python(answer)
    except pydantic.ValidationError as error:
        raise UnavailableError(f"the directory answered what its route does not: {shape.described(error)}") from error
