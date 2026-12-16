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

"""The roster's answer about one person: what they are on now. See docs/roster.md.

`/api/roster/people/<uid>` beside the page at `/people/<uid>`, as the directory's account of the
same uid is at `/api/directory/people/<uid>`: one uid, and each service answers its own part of it. Open
to anyone signed in, as the roster's other reads are.
"""

from __future__ import annotations

import json
import logging
from typing import Final

import quart
from asfauthz.quart.api import API, callable_by
from asfauthz.service_identity import AGENDA

from app.roster import person

_LOGGER: Final = logging.getLogger(__name__)


@API.route("/roster/people/<uid>", methods=["GET"])
@callable_by(AGENDA)
async def roster_person(uid: str) -> quart.Response:
    """What the roster records `uid` as being on now: `{uid, director, offices, pmcs, committees,
    committers}`, each body by id and name. 404 for a uid neither the record nor the directory knows; 503 for
    one the record does not name, where the directory cannot be asked or refuses the roster."""
    try:
        answer = await person.answer(uid)
    except person.DirectoryUnavailableError:
        quart.abort(503, description="the directory cannot be asked now: try again")
    except person.DirectoryRefusedError as error:
        # the two services disagree about who may ask: the deployment's to fix, which only this line tells - BAT's
        # client reads any 5xx as a service that does not answer. The uid as a repr: it is the path's, newlines too
        _LOGGER.error("roster: the directory refuses to say who %r is: %s", uid, error)
        quart.abort(503, description="the directory refuses the roster, and cannot say who this is")
    if answer is None:
        # plain text: the uid is whatever was asked for, and an html answer would render it
        return quart.Response(f"the roster and the directory know nobody '{uid}'", 404, content_type="text/plain")
    # as written, not camel-cased: a contract with readers that are not BAT's own pages
    return quart.Response(json.dumps(answer), 200, content_type="application/json")
