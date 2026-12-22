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

"""Error pages for the CLIENT blueprint: a browser that asked for a page gets a page back."""

from typing import TYPE_CHECKING, Any

import quart

from app.roster import roles

from . import CLIENT

if TYPE_CHECKING:
    from werkzeug.exceptions import HTTPException


# a query a page refuses - out of its bounds, or of the wrong kind - is the reader's to change: answered here with
# what its validation said, rather than with a bare "Bad Request"
@CLIENT.errorhandler(400)
async def handle_bad_request(error: Exception) -> Any:
    detail = getattr(error, "validation_error", None)
    if detail is None:
        # a 400 a route raised itself, about a form rather than an address: answered as before
        return error
    return await quart.render_template("bad_request.html", detail=str(detail)), 400


@CLIENT.errorhandler(403)
async def handle_forbidden(error: HTTPException) -> Any:
    return await quart.render_template("error.html", status_code=403, message=error.description), 403


@CLIENT.errorhandler(404)
async def handle_not_found(error: HTTPException) -> Any:
    return await quart.render_template("error.html", status_code=404, message=error.description), 404


@CLIENT.errorhandler(roles.RolesUnreadError)
async def handle_roles_unread(error: roles.RolesUnreadError) -> Any:
    """A page that needs a role, asked before the roster has read the accounts and the admins once - the admin pages
    too, a blueprint inside this one: the house 503 that says so, and not the 403 of somebody who may not."""
    return await quart.render_template("error.html", status_code=503, message=str(error)), 503


@CLIENT.errorhandler(503)
async def handle_unavailable(error: HTTPException) -> Any:
    """What a page cannot show yet, and why: the record that cannot be read (`app.client.bodies`)."""
    return await quart.render_template("error.html", status_code=503, message=error.description), 503
