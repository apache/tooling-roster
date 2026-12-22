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

"""What an admin does to the roster by hand: read the whole diff of the last round trip, read the files again,
look again for the decisions behind committee-info's edits, import reporter.apache.org's history, and see and run
the import of the reporting lines. Each but looking again answers the document its route writes
(`app/roster/api/operations.py`), and the client asks these in process (`client`), so that BAT's admin pages ask the
roster the same way wherever it runs; looking again came after BAT's pages, and only the roster's own page runs it.
A refusal is `RefusedError` with the route's status, and a feed that cannot be asked is `UnavailableError`, raised
alike in process and over HTTP.
"""

from __future__ import annotations

import logging
from typing import Any, Final

import aiohttp
from asfauthz.quart.service_http import RefusedError, UnavailableError

from app import config
from app.roster import feed, files, line_import, readback, reporter, store

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


class FeedRefusedError(RuntimeError):
    """The board records refused the roster: not the roster refusing the admin, which `RefusedError` is to every
    caller, and not a feed that would answer if asked again. A deployment's error, answered 500."""


class ReporterUnavailableError(UnavailableError):
    """reporter.apache.org did not answer, or not with its files: its own error, so that a page says so of reporter
    and not of the board records feed, which the import asks too."""


def drift(file: str) -> dict[str, Any]:
    """The whole diff of `file` - `CI_TXT` or `CI_YAML` - at the last round trip, and when that was: `checked_at`
    None where committee-info has not been round-tripped since the roster started, and `lines` empty where the file
    came back byte for byte. `ValueError` for a file the round trip does not read."""
    if file not in files.ROUND_TRIP_FILES:
        raise ValueError(f"{file} is not a file of the round trip, which reads {' and '.join(files.ROUND_TRIP_FILES)}")
    last = files.last_drift()
    if last is None:
        return {"checked_at": None, "lines": []}
    return {"checked_at": last.checked_at.isoformat(), "lines": list(last.differences.get(file, []))}


async def reseed() -> dict[str, Any]:
    """Read the roster again from committee-info now, rather than at the daily re-read, and round-trip the files:
    whether they come back byte for byte. Keeps what only the record holds. Refused (409) once it is of record:
    every write reads back what was changed round it then, and this is never needed."""
    if config.get().roster.of_record:
        raise RefusedError(
            409, "the roster is of record; the files are read back only where changed round it, at every write"
        )
    await feed.reread()
    return {"round_trips": (await files.round_trip()).none}


async def look_again() -> readback.LookedAgain:
    """Look again now, rather than at the next catch-up, for the board's decision behind each edit of the last year
    read back from committee-info (`readback.check_again`): under the lock the catch-up holds while it does the same.
    Never raises: where the decisions cannot be read, `failed` says why and no row is changed."""
    async with store.LOCK:
        return await readback.check_again()


async def import_reporter(by: str | None) -> dict[str, Any]:
    """Import reporter.apache.org's history of who joined which committee, once, as the roster's own, by `by`.
    Fills in and never overwrites (`reporter`), so running it again changes nothing the first run or the write API
    has already said. Refused (409) where the files say something the record cannot carry; `ReporterUnavailableError`
    where reporter does not answer, `UnavailableError` where the board records cannot be asked for the first reading,
    and `FeedRefusedError` where they refuse the roster."""
    try:
        committers, pmc = await reporter.fetch()
    except (aiohttp.ClientError, TimeoutError, ValueError) as ex:
        raise ReporterUnavailableError(f"reporter.apache.org does not answer: {ex}") from ex
    async with store.LOCK:
        try:
            await feed.ensure_seeded()
        except RefusedError as ex:
            # the feed refusing the roster, which the caller is not to read as the roster refusing them
            raise FeedRefusedError(str(ex)) from ex
        # read back first, as every write does: saving commits the whole rendering, which would otherwise take
        # back an edit made round the roster
        try:
            async with files.for_update() as roster:
                imported = reporter.import_history(roster, committers, pmc)
                await files.save(roster, imported.changes, store.Provenance("import", by=by))
        except files.UncarriedError as ex:
            _LOGGER.warning("roster: %s, so reporter's history was not imported", ex)
            raise RefusedError(409, f"Nothing was imported: the file has to be put right in svn first. {ex}") from ex
    return {
        "changes": len(imported.changes),
        "pmc_members_not_in_the_file": imported.pmc_members_not_in_the_file,
        "unknown_committees": list(imported.unknown_committees),
    }


def _lines(imported: line_import.Imported, *, seeded: bool) -> dict[str, Any]:
    return {
        "seeded": seeded,
        "lines_set": imported.lines_set,
        "rows": [
            {
                "office": row.office,
                "name": row.name,
                "outcome": str(row.outcome),
                "detail": row.detail,
                "decision": None
                if row.decision is None
                else {
                    "agenda_id": row.decision.agenda_id,
                    "title": row.decision.title,
                    "reports_to": row.decision.reports_to,
                },
            }
            for row in imported.rows
        ],
    }


async def reporting_lines() -> dict[str, Any]:
    """What the import of the reporting lines would do now, office by office, saved nowhere - and whether the
    roster has been seeded, without which it holds no office yet. `UnavailableError` where the board records
    cannot be asked for the decisions."""
    try:
        imported, seeded = await line_import.preview()
    except line_import.FeedUnavailableError as ex:
        raise UnavailableError(f"the board records cannot be asked now: {ex}") from ex
    except RefusedError as ex:
        raise FeedRefusedError(str(ex)) from ex
    return _lines(imported, seeded=seeded)


async def import_reporting_lines(by: str | None) -> dict[str, Any]:
    """Give every office with no reporting line the one the newest adopted decision filed under it sets, by `by`,
    and answer what it did, as `reporting_lines` does. Fills in and never overwrites (`line_import`). Refused (409)
    where the files say something the record cannot carry; `UnavailableError` where the board records cannot be
    asked."""
    try:
        imported = await line_import.run(by)
    except files.UncarriedError as ex:
        _LOGGER.warning("roster: %s, so no reporting line was imported", ex)
        raise RefusedError(409, f"Nothing was imported: the file has to be put right in svn first. {ex}") from ex
    except line_import.FeedUnavailableError as ex:
        raise UnavailableError(f"the board records cannot be asked now: {ex}") from ex
    except RefusedError as ex:
        raise FeedRefusedError(str(ex)) from ex
    return _lines(imported, seeded=True)
