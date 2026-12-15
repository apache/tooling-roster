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

"""What an admin does to the roster by hand (`app.roster.operations`), for an admin, and for BAT core asking on an
admin's behalf from its admin pages. Who made an import is the admin signed in - or, asked by BAT core, the uid its
request names (`by`), as only BAT core's JWT can say."""

from __future__ import annotations

from typing import Any

import quart
from asfauthz.quart.access import require_role, signed_in_uid_or_abort
from asfauthz.quart.api import API, as_written, to_the_end
from asfauthz.quart.service_callers import service_caller
from asfauthz.quart.service_http import RefusedError, UnavailableError
from asfauthz.roles import Role
from asfauthz.service_identity import AGENDA

from app.roster import operations


async def _by() -> str | None:
    """Who the change is by: the uid BAT core's request names, or the admin signed in."""
    if service_caller() == AGENDA:
        sent: Any = await quart.request.get_json(silent=True)
        by = sent.get("by") if isinstance(sent, dict) else None
        if by is not None and not isinstance(by, str):
            quart.abort(400, "by is the uid of the admin the change is made for")
        return by
    return await signed_in_uid_or_abort()


def _refused(error: RefusedError) -> quart.Response:
    return quart.Response(str(error), status=error.status, content_type="text/plain; charset=utf-8")


@API.route("/roster/drift", methods=["GET"])
@require_role(Role.ADMIN, to="read the roster's round trip", callers=(AGENDA,))
async def roster_drift() -> quart.Response:
    """The whole diff of `?file=` - `CI_TXT` or `CI_YAML` - at the last round trip, and when that was
    (`operations.drift`); 400 for another file. Not cached, since committee-info is private."""
    try:
        answer = operations.drift(quart.request.args.get("file", ""))
    except ValueError as error:
        quart.abort(400, str(error))
    response = as_written(answer)
    response.headers["Cache-Control"] = "no-store"
    return response


@API.route("/roster/reseed", methods=["POST"])
@require_role(Role.ADMIN, to="read the roster again from committee-info", callers=(AGENDA,))
async def roster_reseed() -> quart.Response:
    """Read the roster again from committee-info now, and say whether the files round-trip (`operations.reseed`);
    409 once it is of record. A reading goes on to its end where the request goes away (`to_the_end`)."""
    try:
        return as_written(await to_the_end(operations.reseed()))
    except RefusedError as error:
        return _refused(error)


@API.route("/roster/import-reporter", methods=["POST"])
@require_role(Role.ADMIN, to="import reporter's history", callers=(AGENDA,))
async def roster_import_reporter() -> quart.Response:
    """Import reporter.apache.org's history, once, by the admin (`operations.import_reporter`); 409 where the files
    say something the record cannot carry."""
    by = await _by()
    try:
        return as_written(await to_the_end(operations.import_reporter(by)))
    except RefusedError as error:
        return _refused(error)


@API.route("/roster/reporting-lines", methods=["GET"])
@require_role(Role.ADMIN, to="see what the import of the reporting lines does", callers=(AGENDA,))
async def roster_reporting_lines() -> quart.Response:
    """What the import of the reporting lines would do now (`operations.reporting_lines`); 503 where the board
    records cannot be asked."""
    try:
        return as_written(await operations.reporting_lines())
    except UnavailableError as error:
        quart.abort(503, str(error))


@API.route("/roster/import-reporting-lines", methods=["POST"])
@require_role(Role.ADMIN, to="import the reporting lines", callers=(AGENDA,))
async def roster_import_reporting_lines() -> quart.Response:
    """The import of the reporting lines, by the admin, and what it did (`operations.import_reporting_lines`); 409
    where the files say something the record cannot carry, 503 where the board records cannot be asked."""
    by = await _by()
    try:
        return as_written(await to_the_end(operations.import_reporting_lines(by)))
    except RefusedError as error:
        return _refused(error)
    except UnavailableError as error:
        quart.abort(503, str(error))
