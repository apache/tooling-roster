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

"""What the roster records of one person: the bodies they are on now, by uid.

The roster knows a person only as a uid on its bodies. Who the uid is - the name, the account, its LDAP
groups - is the directory's: the roster's page of a person names them as the directory does, and links to
the directory's page of them for the rest. The roster answers which bodies, and nothing private: members.txt
and the forms on file are Secretary records'.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from asfauthz.quart.service_http import RefusedError, UnavailableError

from app.roster import service, store
from app.roster.feed import seed_if_needed
from app.roster.record import VACANT, Body, Kind, Membership

if TYPE_CHECKING:
    from collections.abc import Iterable


class DirectoryUnavailableError(UnavailableError):
    """The directory cannot be asked whether a uid the record does not name is somebody: its own error, so that
    the route says so of the directory and of nothing else that does not answer."""


class DirectoryRefusedError(Exception):
    """The directory refuses to say whether a uid the record does not name is somebody - it does not take the
    roster's JWT, say. Not a `DirectoryUnavailableError`: no retry puts it right, only the deployment."""


async def bodies() -> list[Body]:
    """Every body the record holds, current or ended, seeding the record on the first read ever."""
    if not await store.is_seeded():
        async with store.LOCK:
            await seed_if_needed()
    return [Body.model_validate(row.document) for row in await service.get_roster_bodies()]


def _on(memberships: Iterable[Membership], uid: str) -> Membership | None:
    return next((m for m in memberships if m.uid == uid and m.current), None)


def _recorded(uid: str, record: Iterable[Body]) -> bool:
    """Whether the record names `uid` anywhere, now or before: a chair, a holder, a member or a committer
    of any body, current or ended."""
    return any(
        uid in (body.chair, body.holder) or any(m.uid == uid for m in [*body.pmc, *(body.committers or [])])
        for body in record
    )


async def known(uid: str, record: Iterable[Body]) -> bool:
    """Whether `uid` is somebody: the record names them, or the directory has an account for them. Raises
    `DirectoryUnavailableError` for a uid the record does not name where the directory cannot be asked: nobody
    can then be said to be nobody. The vacancy is nobody."""
    from app.directory import client as directory

    if uid == VACANT:
        return False
    if _recorded(uid, record):
        return True
    try:
        return await directory.find(uid) is not None
    except directory.UnavailableError as error:
        raise DirectoryUnavailableError(str(error)) from error
    except RefusedError as error:
        raise DirectoryRefusedError(str(error)) from error


def _seat(body: Body) -> dict[str, Any]:
    return {"id": body.id, "name": body.name, "kind": str(body.kind)}


def _sits_on(body: Body, uid: str) -> dict[str, Any] | None:
    """`uid` on this body's `pmc` list or in its chair, as a row: a chair section 3 does not list among the
    members still chairs it, and has no day."""
    on = _on(body.pmc, uid)
    chairs = body.chair == uid and not body.kind.is_office
    if on is None and not chairs:
        return None
    return {**_seat(body), "joined": on.joined if on is not None else None, "chair": chairs}


def memberships(uid: str, record: Iterable[Body]) -> dict[str, Any]:
    """What `uid` is on now, as the roster's API answers it: the board, the offices they hold, the PMCs
    and the other committees they sit on - an office's advisory committee among them - and the projects
    they commit to. Each in name order; a body that has ended is left out."""
    director: dict[str, Any] | None = None
    offices: list[dict[str, Any]] = []
    pmcs: list[dict[str, Any]] = []
    committees: list[dict[str, Any]] = []
    committers: list[dict[str, Any]] = []
    for body in sorted((b for b in record if b.current), key=lambda b: (b.name.casefold(), b.id)):
        sits = _sits_on(body, uid)
        if body.kind == Kind.BOARD:
            director = {"joined": sits["joined"]} if sits is not None else director
        elif sits is not None:
            (pmcs if body.kind == Kind.PMC else committees).append(sits)
        if body.kind.is_office and body.holder == uid:
            offices.append(_seat(body))
        if (commits := _on(body.committers or [], uid)) is not None:
            committers.append({**_seat(body), "joined": commits.joined})
    return {
        "uid": uid,
        "director": director,
        "offices": offices,
        "pmcs": pmcs,
        "committees": committees,
        "committers": committers,
    }


async def answer(uid: str) -> dict[str, Any] | None:
    """What `GET /api/roster/people/<uid>` answers: what `uid` is on now (`memberships`) - or None, its 404,
    for a uid neither the record nor the directory knows. `DirectoryUnavailableError` and `DirectoryRefusedError`,
    its 503s, as `known` raises them."""
    record = await bodies()
    if not await known(uid, record):
        return None
    return memberships(uid, record)
