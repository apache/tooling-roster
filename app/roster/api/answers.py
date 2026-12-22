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

"""What BAT core asks the roster besides the record itself: who joined and left a body in a window, the bodies
section 1 lists, what the roster says of itself on the server status page, and a reading of the files
now. Each answers what
`app.roster.client` answers in process, written as it is (`as_written`), not camel-cased. See
docs/roster.md."""

from __future__ import annotations

import datetime
import re

import quart
from asfauthz.quart.access import require_role
from asfauthz.quart.api import API, as_written, callable_by, callable_only_by, to_the_end
from asfauthz.quart.service_http import UnavailableError
from asfauthz.roles import Role
from asfauthz.service_identity import AGENDA

from app import read_only
from app.roster import bodies, membership_log, status, wire


def _day(name: str) -> datetime.date:
    """The query's `name`, a day written `YYYY-MM-DD` and nothing else `date.fromisoformat` reads; a 400 else."""
    text = quart.request.args.get(name) or ""
    try:
        day = datetime.date.fromisoformat(text)
    except ValueError:
        quart.abort(400, f"{name} is a day, YYYY-MM-DD")
    if day.isoformat() != text:
        quart.abort(400, f"{name} is a day, YYYY-MM-DD")
    return day


@API.route("/roster/record/<body_id>/changes", methods=["GET"])
@callable_by(AGENDA)
async def roster_membership_changes(body_id: str) -> quart.Response:
    """Who joined and who left the body whose id is `body_id` now - its PMC, and its committers - on the days
    from `?since=` to `?until=`, both included, in UTC, as `membership_log.document` writes it. Anyone signed
    in, as the body's events are. 404 where the roster has no such body; 400 for a window that is not one."""
    since, until = _day("since"), _day("until")
    try:
        found = await membership_log.document(body_id, since, until)
    except ValueError as error:
        quart.abort(400, str(error))
    if found is None:
        quart.abort(404, f"the roster has no body '{body_id}'")
    return as_written(found)


@API.route("/roster/listed", methods=["GET"])
@callable_by(AGENDA)
async def roster_listed() -> quart.Response:
    """The bodies section 1 lists today, each body's document with the name it is listed under beside it
    (`listed_as`), in section 1's order (`bodies.listed_documents`); with `?record_ids=true`, each under the id
    the record keeps it by. Anyone signed in, as the bodies are. 503 where the files cannot be read into
    bodies."""
    try:
        found = await bodies.listed_documents(record_ids=quart.request.args.get("record_ids") == "true")
    except UnavailableError as error:
        quart.abort(503, str(error))
    return as_written(found)


@API.route("/roster/status", methods=["GET"])
@require_role(Role.ADMIN, to="read the roster's status", callers=(AGENDA,))
async def roster_status() -> quart.Response:
    """What the roster says of itself on BAT's server status page (`client.status` in BAT), with the change whose id is
    `?including=`, however old. An admin, and BAT core. Through `wire.Status`, which writes the times of the
    document as text."""
    including = quart.request.args.get("including")
    if including is not None and not re.fullmatch(r"[0-9]{1,18}", including):
        quart.abort(400, "including is the id of a change")
    answer = await status.document(None if including is None else int(including))
    return as_written(wire.Status.model_validate(answer).model_dump(mode="json"))


@API.route("/roster/refresh", methods=["POST"])
# BAT's digest asks it while read-only too: it answers there as after a reading that could not be done (`read_again`)
@read_only.let_through
@callable_only_by(AGENDA)
async def roster_refresh() -> quart.Response:
    """Read the files again now, and answer `null` once the reading is over (`client.refresh` in BAT). BAT core alone,
    by the JWT it signs: its reporting digest sends at 00:00 UTC and needs a reading begun after the end of the day
    before. Files that cannot be read are logged and leave the last reading in place, so the answer is the same:
    `RoleChanges.covered_until` says which reading an answer reaches. A reading goes on to its end where the
    request goes away (`to_the_end`)."""
    await to_the_end(bodies.read_again())
    return as_written(None)
