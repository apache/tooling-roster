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

"""reporter.apache.org's history of who joined which committee, imported once as the roster's own.

reporter is the only thing that has tracked when a committer joined a project, and it commits what
it tracks into the Foundation's public subversion as `{committee: {uid: [name, epoch]}}`. Two traps
in that, both said in `feat/reporting-digest`'s reader too: the epoch is seconds UTC, so a
local-timezone reading lands a date a day out; and `0` means joined before reporter began tracking,
not 1970 - about half the committer rows.

Imported rather than read: once the roster is where committers are added, reporter's history is
where they were, and it stops being a source. So the import fills in and never overwrites -
committers for a body that tracks none yet, and a joining date where the record has none. Who is on
a PMC stays committee-info.txt's answer, and a PMC member reporter has and the file does not is
counted, not added.
"""

from __future__ import annotations

import dataclasses
import datetime
from typing import TYPE_CHECKING, Any, Final

import aiohttp

from app.roster.record import BEFORE_TRACKING, Membership
from app.roster.store import Change

if TYPE_CHECKING:
    from collections.abc import Mapping

    from app.roster.store import Roster

_SVN_BASE: Final[str] = "https://svn.apache.org/repos/asf/comdev/reporter.apache.org/trunk/data/history/"
COMMITTERS_URL: Final[str] = f"{_SVN_BASE}projects.json"
PMC_URL: Final[str] = f"{_SVN_BASE}pmcs.json"

_FETCH_TIMEOUT: Final = aiohttp.ClientTimeout(total=60)


@dataclasses.dataclass
class Imported:
    changes: list[Change] = dataclasses.field(default_factory=list)
    unknown_committees: list[str] = dataclasses.field(default_factory=list)
    """Committees reporter has and the roster does not - renamed, retired before the file, or a typo."""
    pmc_members_not_in_the_file: int = 0


def joined_on(epoch: Any) -> str | None:
    """reporter's epoch as the roster's date: UTC, and `0` said as `before-tracking`."""
    try:
        seconds = int(epoch)
    except TypeError, ValueError:
        return None
    if seconds == 0:
        return BEFORE_TRACKING
    return datetime.datetime.fromtimestamp(seconds, datetime.UTC).date().isoformat()


def _people(rows: Any) -> dict[str, str | None]:
    if not isinstance(rows, dict):
        return {}
    return {
        str(uid): joined_on(row[1] if isinstance(row, list) and len(row) > 1 else None) for uid, row in rows.items()
    }


def _import_committers(roster: Roster, committee_id: str, rows: Any, imported: Imported) -> None:
    body = roster.bodies.get(committee_id)
    if body is None:
        imported.unknown_committees.append(committee_id)
    elif body.committers is None:
        body.committers = [Membership(uid=uid, joined=joined) for uid, joined in sorted(_people(rows).items())]
        imported.changes.append(Change(body.id, f"{len(body.committers)} committers imported from reporter.apache.org"))


def _date_pmc_members(roster: Roster, committee_id: str, rows: Any, imported: Imported) -> None:
    body = roster.bodies.get(committee_id)
    if body is None:
        if committee_id not in imported.unknown_committees:
            imported.unknown_committees.append(committee_id)
        return
    dated = 0
    for uid, joined in _people(rows).items():
        membership = next((m for m in body.pmc if m.uid == uid and m.current), None)
        if membership is None:
            imported.pmc_members_not_in_the_file += 1
        elif membership.joined is None and joined is not None:
            membership.joined = joined
            dated += 1
    if dated:
        imported.changes.append(Change(body.id, f"{dated} PMC joining dates imported from reporter.apache.org"))


def import_history(roster: Roster, committers: Mapping[str, Any], pmc: Mapping[str, Any]) -> Imported:
    """Lay reporter's history over the roster, filling in what the record lacks."""
    imported = Imported()
    for committee_id, rows in committers.items():
        _import_committers(roster, committee_id, rows, imported)
    for committee_id, rows in pmc.items():
        _date_pmc_members(roster, committee_id, rows, imported)
    return imported


async def fetch() -> tuple[dict[str, Any], dict[str, Any]]:
    async with aiohttp.ClientSession(timeout=_FETCH_TIMEOUT) as session:
        found = []
        for url in (COMMITTERS_URL, PMC_URL):
            async with session.get(url) as response:
                response.raise_for_status()
                found.append(await response.json(content_type=None))
    return found[0], found[1]
