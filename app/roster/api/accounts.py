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
"""The accounts the roster's pages name, which BAT's pages asked BAT core for (apache/tooling-agenda,
`GET /api/users` and `GET /api/users/named`): a search of the directory's accounts, for a form that adds somebody to a
body, and the names of the uids a page holds. Each in the shape BAT's answered, so that the islands moved from BAT
read them unchanged - but for the standing a person block shows beside a name (Member, Emeritus), which BAT took from
members.txt and the roster does not read. For whoever the record is read by; neither answers an address."""

from __future__ import annotations

import json
from typing import Final

import quart
from asfauthz.quart.api import API
from asfauthz.quart.service_http import RefusedError, UnavailableError

from app.directory import client as directory
from app.roster import store

MAX_SEARCH: Final[int] = 200
"""The longest search taken: nobody types more, and refusing more costs an honest caller nothing."""

MAX_FOUND: Final[int] = 50
"""The most accounts a search answers: a form offers a short list under its field."""

MAX_NAMED: Final[int] = 500
"""More uids than any one body has people, as BAT's route takes."""


def _answered(document: object, status: int = 200) -> quart.Response:
    return quart.Response(json.dumps(document), status, content_type="application/json")


@API.route("/roster/accounts", methods=["GET"])
async def roster_accounts() -> quart.Response:
    """The directory's accounts whose uid or name holds `?search=`, any case, by uid, at most `MAX_FOUND`:
    `{data: [{uid, publicName}], count}`, `count` being how many matched. Text, not a pattern: a pattern a reader
    types can take the process with it. 400 for a search longer than `MAX_SEARCH`; 503 where the directory does not
    answer (`app.api`)."""
    term = quart.request.args.get("search", "")
    if len(term) > MAX_SEARCH:
        return _answered({"error": f"search pattern is longer than {MAX_SEARCH} characters"}, 400)
    wanted = term.casefold()
    found = [
        person
        for person in (await directory.known()).values()
        if wanted in person.uid.casefold() or (person.name is not None and wanted in person.name.casefold())
    ]
    found.sort(key=lambda person: person.uid)
    data = [{"uid": person.uid, "publicName": person.name} for person in found[:MAX_FOUND]]
    return _answered({"data": data, "count": len(found)})


@API.route("/roster/named", methods=["GET"])
async def roster_named() -> quart.Response:
    """How the roster's pages name each uid asked for, `?uid=` once per person: `[{uid, name}]`, the name the
    directory has, or the one committee-info writes them with, or the uid for somebody the directory knows by no
    name. A uid known to neither is left out, and a page shows it bare. Where the directory cannot be asked, the
    names committee-info writes alone, as a page's own names are (`app.client.bodies`). 400 for more than
    `MAX_NAMED`."""
    uids = list(dict.fromkeys(quart.request.args.getlist("uid")))
    if len(uids) > MAX_NAMED:
        return _answered([], 400)
    try:
        known = await directory.known()
    except UnavailableError, RefusedError:
        known = {}
    layout = (await store.load()).layout
    written = layout.people() if layout is not None else {}
    named = []
    for uid in uids:
        account, person = known.get(uid), written.get(uid)
        if account is None and person is None:
            continue
        name = (account.name if account is not None else None) or (person.name if person is not None else None)
        named.append({"uid": uid, "name": name or uid})
    return _answered(named)
