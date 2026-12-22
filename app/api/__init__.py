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
"""The JSON API, on the shared `API` blueprint (`asfauthz.quart.api`), under /api: the routes the Svelte islands
talk to, and the roster's own (`app.roster.api`). The blueprint's guard comes with it - a session, or a JWT of a
service a route names - and so do its answers to an error, as plain text.

This blueprint grants no cross-origin access, and needs none: the app's own frontend is served from this origin.
"""

import logging
from typing import TYPE_CHECKING, Final

from asfauthz.quart.api import API as API
from asfauthz.quart.api import plain
from asfauthz.quart.service_http import UnavailableError

from app import read_only
from app.roster import api as roster
from app.roster import roles as roster_roles
from app.roster_working_copy import NoFilesError

from . import routes

if TYPE_CHECKING:
    import quart

_LOGGER: Final = logging.getLogger(__name__)


@API.errorhandler(UnavailableError)
async def answer_a_service_that_does_not_answer(error: UnavailableError) -> quart.Response:
    """A service the roster asks that does not answer - the board records feed, which the record's first read seeds
    from (`feed.seed_if_needed`), or the directory - where a route lets it through: 503, as a route answers files it
    cannot read, and not the blueprint's 500. Logged with where it was asked, which the answer does not name."""
    _LOGGER.warning("roster: a service it asks did not answer: %s", error)
    return plain("a service the roster asks cannot answer just now: try again", 503)


@API.errorhandler(roster_roles.RolesUnreadError)
async def answer_roles_unread(error: roster_roles.RolesUnreadError) -> quart.Response:
    """A check of who the reader is before the roster has read the accounts and the admins once: 503 that says so, and
    not the 403 of somebody who may not - nor "try again", since a directory that refuses the roster is the
    deployment's to fix. `app.tasks` reads them again every minute until they are read."""
    return plain(str(error), 503)


@API.errorhandler(NoFilesError)
async def answer_no_files(error: NoFilesError) -> quart.Response:
    """An instance with no working copy (`roster.working_copy` unset), where a route reads the files and lets the error
    through - the record's first read, which seeds from them: 503 that says so, and not the blueprint's 500."""
    return plain(str(error), 503)


@API.errorhandler(read_only.ReadOnlyError)
async def answer_read_only(error: read_only.ReadOnlyError) -> quart.Response:
    """A write the read-only switch stopped past its gate - the record's first read, which seeds it: 503 with the
    reason, as the gate answers, and not the blueprint's 500."""
    return await read_only.answer_past_the_gate(error)


__all__ = ["API", "roster", "routes"]
