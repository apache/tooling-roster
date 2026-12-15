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

"""What the roster read back from committee-info that only the board decides, and the decision it found
for each - the Secretary's to read beside the changes made round the roster in LDAP. See
`app.roster.readback`."""

from __future__ import annotations

from typing import Any, Final

from asfauthz.quart.access import require_role
from asfauthz.quart.api import API
from asfauthz.roles import Role

from app.roster import service

_ROWS: Final[int] = 200


@API.route("/roster/readbacks", methods=["GET"])
@require_role(Role.SECRETARY, Role.ADMIN, to="read what the roster read back from committee-info")
async def roster_readbacks() -> tuple[list[dict[str, Any]], int]:
    """The newest 200, newest first: the body, what changed, and the board decision found that carries
    it - its title and meeting - or none; `checked` false where the decisions could not be read
    and nothing was looked for."""
    return [
        {
            "at": row.at.isoformat(),
            "body_id": row.body_id,
            "body_name": row.body_name,
            "change": row.change,
            "summary": row.summary,
            "was": row.was,
            "now": row.now,
            "decision_title": row.decision_title,
            "decision_agenda": row.decision_agenda,
            "decision_says_who": row.decision_says_who,
            "checked": row.checked,
        }
        for row in await service.get_roster_readbacks(_ROWS)
    ], 200
