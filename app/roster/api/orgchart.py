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

"""The org chart, as the roster's record has it (`app.roster.orgchart`). Open to anybody (`public`): it says whom
each office and each board and President's committee reports to, and who holds or chairs it by uid. The
Foundation's leadership page (https://www.apache.org/foundation/leadership.html) lists the committees' chairs by name;
Officers & Directors at `/roster`, public too, names the offices' holders."""

from __future__ import annotations

import json
from typing import Final

import quart
from asfauthz.quart.api import API, public

from app.roster import orgchart

_FRESH_FOR: Final[int] = 300
"""How long a reader may keep the chart: a line changes at a board meeting, and a holder not much oftener."""

_UNREAD: Final[str] = "the roster has not read its record yet"


@API.route("/roster/orgchart", methods=["GET"])
@public
async def roster_orgchart() -> quart.Response:
    """`[{id, name, kind, holder, reports_to, basis}]`, the board first: see `orgchart.chart`. 503, kept by
    nobody, before the record is first read from the files: a chart of the board alone would read as a
    Foundation with no officers."""
    chart = await orgchart.answer()
    if chart is None:
        return quart.Response(_UNREAD, 503, content_type="text/plain", headers={"Cache-Control": "no-store"})
    # as written, not camel-cased: a contract with readers that are not BAT's own pages
    return quart.Response(
        json.dumps(chart),
        200,
        content_type="application/json",
        headers={"Cache-Control": f"public, max-age={_FRESH_FOR}"},
    )
