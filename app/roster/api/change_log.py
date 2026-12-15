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

"""The roster's change log, read from a cursor: what the directory service carries into LDAP, served as
BAT's client reads it (`app.roster.client.changes` in BAT). See `app.roster.change_feed`.

Read from the log itself and not through the client, which asks this route where the roster's url is set."""

from __future__ import annotations

import json
import re

import quart
from asfauthz.quart.access import require_role
from asfauthz.quart.api import API
from asfauthz.roles import Role
from asfauthz.service_identity import AGENDA, DIRECTORY

from app.roster import service, wire


@API.route("/roster/changes", methods=["GET"])
@require_role(Role.SECRETARY, Role.ADMIN, to="read the roster's change log", callers=(AGENDA, DIRECTORY))
async def roster_changes() -> quart.Response:
    """`[{id, body_id, body_kind, body_name, change, uid, detail, source, by, publication, vote, at}]`, the
    changes after `?after=<id>` (from the start without it) in the order the roster made them, at most
    `?limit=<n>` and never more than `wire.CHANGES_PER_READ`. Keys as the log writes them."""
    after = _count("after", 0)
    limit = _count("limit", wire.CHANGES_PER_READ)
    if limit == 0:
        quart.abort(400, "limit is at least 1")
    rows = await service.get_roster_changes(after=after, limit=min(limit, wire.CHANGES_PER_READ))
    entries = [wire.Change.model_validate(row).document() for row in rows]
    return quart.Response(json.dumps(entries), 200, content_type="application/json")


def _count(name: str, default: int) -> int:
    value = quart.request.args.get(name)
    if value is None:
        return default
    if not re.fullmatch(r"[0-9]{1,18}", value):
        quart.abort(400, f"{name} is a whole number")
    return int(value)
