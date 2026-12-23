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

"""The alias table (`app.aliases.table`): each body's id with the names the record writes it by, so BAT and the
directory read one table rather than each keeping a copy of aliases.yaml. Open to anybody (`public`), as the org
chart is: the names are the record's, and the record is public."""

from __future__ import annotations

import json
from typing import Final

import quart
from asfauthz.quart.api import API, public

from app import aliases

_FRESH_FOR: Final[int] = 3600
"""How long a reader may keep the table: it changes only when the roster is deployed with another aliases.yaml."""


@API.route("/roster/aliases", methods=["GET"])
@public
async def roster_aliases() -> quart.Response:
    """`{committees, offices, tlps}`, each `{id: name or [names]}`, in the shape of aliases.yaml."""
    return quart.Response(
        json.dumps(aliases.table()),
        200,
        content_type="application/json",
        headers={"Cache-Control": f"public, max-age={_FRESH_FOR}"},
    )
