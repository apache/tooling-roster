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
"""What an admin does to the roster by hand, on one page (`/admin/roster`): when committee-info was last round-tripped
and the whole diff of each file that did not come back, reading the files again, looking again for the decisions
behind committee-info's edits, reporter's history, and the import of the reporting lines. Each runs what its route
of the API runs (`app.roster.operations`, `app/roster/api/operations.py`), which BAT's admin pages asked while BAT ran
the roster - but the looking again, which came after and is this page's alone - and the page it answers says what it
did, or why it did nothing. The blueprint's guard lets only an admin in (`app.admin`)."""

from __future__ import annotations

import datetime
import logging
from typing import Final

import quart
from asfauthz.quart.api import to_the_end
from asfauthz.quart.service_http import RefusedError, UnavailableError

from app import access, config
from app.roster import files, operations

from . import ADMIN

_LOGGER: Final = logging.getLogger(__name__)

_FEED_REFUSES: Final = (
    "the board records feed refuses the roster. That is the deployment's to put right - the feed does not take the "
    "roster's token - and trying again will not help."
)


def said(at: datetime.datetime) -> str:
    """A time in prose, as the design book writes one (§07, §10): absolute, with its zone - `Wed 18 Jun 2025, 21:00
    UTC`."""
    utc = at.astimezone(datetime.UTC)
    return f"{utc:%a} {utc.day} {utc:%b %Y, %H:%M} UTC"


async def _page(*, done: str | None = None, failed: str | None = None, status: int = 200) -> tuple[str, int]:
    """The operations page, with what the last action did or why it did nothing."""
    drift = files.last_drift()
    page = await quart.render_template(
        "roster-operations.html",
        drift=drift,
        checked=said(drift.checked_at) if drift is not None else None,
        of_record=config.get().roster.of_record,
        done=done,
        failed=failed,
    )
    return page, status


@ADMIN.route("/roster")
async def roster_operations() -> tuple[str, int]:
    return await _page()


@ADMIN.route("/roster-drift")
async def roster_drift_diff() -> quart.Response:
    """The whole diff of `?file=` at the last round trip, as text: the operations page links it for each file that did
    not come back. `?checked_at=` names the check the page showed, and a newer one answers 409: the page and the diff
    are then always of one comparison. Not cached, since committee-info is private. The file is a query, as the API's
    `GET /api/roster/drift?file=` takes it."""
    file = quart.request.args.get("file", "")
    try:
        drift = operations.drift(file)
    except ValueError as error:
        return _plain(f"{error}.\n", 404)
    if drift["checked_at"] is None:
        return _plain("committee-info has not been round-tripped since the roster started, so there is no diff.\n", 404)
    shown = quart.request.args.get("checked_at")
    if shown is not None and shown != drift["checked_at"]:
        return _plain(f"A newer check, at {drift['checked_at']}, replaced the one the page showed: reload it.\n", 409)
    if not drift["lines"]:
        return _plain(f"{file} does not differ from the record at the last check, {drift['checked_at']}.\n", 404)
    return _plain("\n".join(drift["lines"]))


def _plain(body: str, status: int = 200) -> quart.Response:
    return quart.Response(
        body, status=status, content_type="text/plain; charset=utf-8", headers={"Cache-Control": "no-store"}
    )


@ADMIN.route("/roster/reseed", methods=["POST"])
async def reseed_roster() -> tuple[str, int]:
    """Read the roster again from committee-info now, rather than at the daily re-read, and round-trip the files. Keeps
    what only the record holds. Refused once the roster is of record. Goes on to its end where the request goes away
    (`to_the_end`)."""
    try:
        reseeded = await to_the_end(operations.reseed())
    except RefusedError as error:
        return await _page(failed=f"The files were not read again: {error.message}.", status=error.status)
    if reseeded["round_trips"]:
        return await _page(done="Read the files again. Both come back byte for byte.")
    return await _page(done="Read the files again. They do not come back byte for byte: the diff is below.")


@ADMIN.route("/roster/look-again", methods=["POST"])
async def look_again_for_decisions() -> tuple[str, int]:
    """Look again now for the board's decision behind each edit of the last year read back from committee-info, as
    each catch-up of the feed does at its end. Goes on to its end where the request goes away (`to_the_end`)."""
    looked = await to_the_end(operations.look_again())
    nothing = "Nothing was looked at again"
    if isinstance(looked.failed, UnavailableError):
        return await _page(failed=f"{nothing}: the board records feed does not answer. Try again later.", status=503)
    if isinstance(looked.failed, RefusedError):
        return await _page(failed=f"{nothing}: {_FEED_REFUSES}", status=500)
    if looked.failed is not None:
        return await _page(failed=f"{nothing}: it failed, and the roster's log says why.", status=500)
    rows = "row" if looked.looked == 1 else "rows"
    said = "none changed" if looked.changed == 0 else f"{looked.changed} changed"
    if looked.unmatched:
        said += f", and {looked.unmatched} could not be matched: the roster's log says why"
    return await _page(done=f"Looked again at {looked.looked} {rows} of the last year: {said}.")


@ADMIN.route("/roster/import-reporter", methods=["POST"])
async def import_reporter_history() -> tuple[str, int]:
    """Import reporter.apache.org's history of who joined which committee, once, as the roster's own. Fills in and never
    overwrites, so running it again changes nothing the first run or the write API has already said."""
    by = (await access.user_or_abort()).uid
    not_imported = "Reporter's history was not imported"
    try:
        imported = await to_the_end(operations.import_reporter(by))
    except RefusedError as error:
        # "Nothing was imported: the file has to be put right in svn first. ...", as the operation says it
        return await _page(failed=error.message, status=error.status)
    except operations.ReporterUnavailableError as error:
        _LOGGER.warning("roster: reporter's history was not imported: %s", error)
        return await _page(failed=f"{not_imported}: reporter.apache.org does not answer. Try again later.", status=503)
    except UnavailableError as error:
        _LOGGER.warning("roster: reporter's history was not imported: %s", error)
        return await _page(
            failed=f"{not_imported}: the board records feed, which the roster first reads its record against, does not "
            "answer. Try again later.",
            status=503,
        )
    except operations.FeedRefusedError as error:
        _LOGGER.error("roster: reporter's history was not imported, the board records refuse the roster: %s", error)
        return await _page(failed=f"{not_imported}: {_FEED_REFUSES}", status=500)
    unknown = ", ".join(imported["unknown_committees"]) or "none"
    changes = imported["changes"]
    return await _page(
        done=f"Imported reporter's history: {changes} {'change' if changes == 1 else 'changes'}. "
        f"PMC members reporter has and committee-info.txt does not: {imported['pmc_members_not_in_the_file']}. "
        f"Committees the roster does not have: {unknown}."
    )


@ADMIN.route("/roster/reporting-lines")
async def reporting_lines_page() -> tuple[str, int]:
    """What the import of the reporting lines would do now, office by office, and the form that does it. Reads only."""
    try:
        lines = await operations.reporting_lines()
    except operations.FeedRefusedError as error:
        _LOGGER.error("roster: the reporting lines were not previewed, the board records refuse the roster: %s", error)
        return await _lines_page(failed=f"Nothing is shown: {_FEED_REFUSES}", status=500)
    except UnavailableError as error:
        # "the board records cannot be asked now: ...", as `operations.reporting_lines` says it
        return await _lines_page(failed=f"Nothing is shown: {error}. Try again later.", status=503)
    return await _lines_page(lines=lines)


@ADMIN.route("/roster/import-reporting-lines", methods=["POST"])
async def import_reporting_lines() -> tuple[str, int]:
    """Give every office with no reporting line the one the newest adopted decision filed under it sets, once, and
    answer the page with what it did. Fills in and never overwrites, so running it again changes nothing."""
    by = (await access.user_or_abort()).uid
    try:
        lines = await to_the_end(operations.import_reporting_lines(by))
    except RefusedError as error:
        return await _lines_page(failed=error.message, status=error.status)
    except operations.FeedRefusedError as error:
        _LOGGER.error("roster: no reporting line was imported, the board records refuse the roster: %s", error)
        return await _lines_page(failed=f"Nothing was imported: {_FEED_REFUSES}", status=500)
    except UnavailableError as error:
        return await _lines_page(failed=f"Nothing was imported: {error}. Try again later.", status=503)
    return await _lines_page(lines=lines, done=True)


async def _lines_page(
    *, lines: dict | None = None, done: bool = False, failed: str | None = None, status: int = 200
) -> tuple[str, int]:
    page = await quart.render_template("roster-reporting-lines.html", imported=lines, done=done, failed=failed)
    return page, status
