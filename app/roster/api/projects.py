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

"""The roster's list of the projects a person may name on an ICLA: every PMC section 1 lists, and every
podling still incubating. Open to anybody (`public`): the Secretary's submission form in
tooling-secretary-records reads it, on its server, for somebody who has no account yet. The roster's to
answer, as it answers which bodies exist (`app.roster.bodies`), under the roster's part of the API."""

import asyncio
import contextlib
import dataclasses
import logging
import math
import time
from typing import Any, Final

from asfauthz.quart.api import API, public

from app.roster import bodies, podlings
from app.roster.record import Kind

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

_UNREAD: Final[str] = "the roster cannot read which projects exist just now"

_FRESH_FOR: Final[float] = 60.0
"""How long a read is kept before the files are read again - a failed read as much as one that worked,
since anybody may ask, and as often as they like."""

_READ_FOR: Final[float] = 30.0
"""How long a read may take before it counts as failed: one that hung would otherwise be the last."""

_WAIT_FOR: Final[float] = 10.0
"""How long a request with no list kept waits for a read before it answers 503."""

_STALE_FOR: Final[float] = 3600.0
"""How long a list is served after it was read, through the failed reads after it, and so that a list
nobody can read again stops being handed out as current. `max-age` counts down the same hour, so a
reader keeps it no longer either."""


@dataclasses.dataclass
class _Kept:
    projects: list[dict[str, str]] | None = None
    """The last list read."""
    good_at: float = 0.0
    """When it was read."""
    read_at: float | None = None
    """When the last read ended, whether or not it worked."""
    reading: asyncio.Task[None] | None = None
    """The read under way: one task, which every request waits on and none can cancel by going away."""


_KEPT: Final = _Kept()


async def _projects() -> list[dict[str, str]] | None:
    """The projects, or None where either source cannot be read or names none."""
    listed = await bodies.listed_by_record_id()
    pmcs = [{"id": body.id, "name": name, "kind": "pmc"} for body, name in listed if body.kind == Kind.PMC]
    incubating = podlings.incubating(await podlings.register(update=False) or [])
    if not pmcs or not incubating:
        return None
    graduated = {pmc["id"] for pmc in pmcs}
    projects = pmcs + [
        {"id": podling.id, "name": podling.name, "kind": "podling"}
        for podling in incubating
        if podling.id not in graduated
    ]
    return sorted(projects, key=lambda project: project["name"].casefold())


async def _read() -> None:
    try:
        projects = await asyncio.wait_for(_projects(), _READ_FOR)
    except Exception:
        _LOGGER.exception("roster: could not read the projects")
    else:
        if projects is None:
            _LOGGER.warning("roster: the projects read as none; keeping the list read before")
        else:
            _KEPT.projects, _KEPT.good_at = projects, time.monotonic()
    finally:
        _KEPT.read_at, _KEPT.reading = time.monotonic(), None


def _kept() -> list[dict[str, str]] | None:
    if _KEPT.projects is None or time.monotonic() - _KEPT.good_at > _STALE_FOR:
        return None
    return _KEPT.projects


async def _current() -> list[dict[str, str]] | None:
    """The list to answer with. Where the last read is a minute old a read starts, shared by every request
    that arrives while it runs. A request with a list kept answers with it at once; one with none waits
    for the read, for a while."""
    if _KEPT.reading is None and (_KEPT.read_at is None or time.monotonic() - _KEPT.read_at >= _FRESH_FOR):
        _KEPT.reading = asyncio.ensure_future(_read())
    reading = _KEPT.reading
    if reading is not None and _kept() is None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(reading), _WAIT_FOR)
    return _kept()


@API.route("/roster/projects", methods=["GET"])
@public
async def roster_projects() -> tuple[Any, int, dict[str, str]]:
    """Each project's id - what a form sends, and the id the roster's record keeps it by
    (`bodies.listed_by_record_id`) - its name as section 1 lists it, and whether it is a PMC or a podling,
    in name order whatever the case. It names nothing but what section 1 of committee-info.txt and the
    Incubator's register publish already: no chair, no person, no private list.

    A podling that has graduated is a PMC: where section 1 lists it before the register says so, it is
    listed once, as the PMC. Where either cannot be read, it answers the list read before, for up to an
    hour after it was read; with none, 503 and nothing cached, so that a reader keeps the list it had rather
    than take none, or a partial one, for an hour. Whatever the failure, it says nothing of it: what an
    exception says is not for somebody with no session to read."""
    projects = await _current()
    if projects is None:
        return {"error": _UNREAD}, 503, {"Cache-Control": "no-store"}
    # an hour from when it was read: a project established at a meeting is on the form by the time anybody
    # it invites opens it, and a list served late in its hour is not kept for most of another
    left = max(0, math.ceil(_STALE_FOR - (time.monotonic() - _KEPT.good_at)))
    return projects, 200, {"Cache-Control": f"public, max-age={left}"}


async def forget() -> None:
    """For tests: nothing kept, and no read left running into the next test's event loop."""
    reading = _KEPT.reading
    if reading is not None:
        reading.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await reading
    _KEPT.projects, _KEPT.good_at, _KEPT.read_at, _KEPT.reading = None, 0.0, None, None
