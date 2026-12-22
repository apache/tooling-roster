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
"""The banner on every page, and the switch that makes the roster read-only (`app.read_only`), on one page
(`/admin/banner`): what is in force, the form that changes it, and the messages set before, to use again. The
blueprint's guard lets only an admin in (`app.admin`)."""

from __future__ import annotations

import dataclasses
import logging
from typing import TYPE_CHECKING, Final

import quart
import quart_schema

from app import access, read_only
from app.roster import feed, notices
from app.roster import service as roster_service

from . import ADMIN

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import werkzeug.wrappers

_LOGGER: Final = logging.getLogger(__name__)

MAX_BANNER: Final = 1000
"""The longest message the banner takes: it is on every page, and in every refusal."""


def _held() -> tuple[Callable[[], Awaitable[None]], ...]:
    """What runs at once when an admin makes the roster writable again, rather than at the next hour, announcement or
    commit: the catch-ups on the board records feed and on the roster's changes, and committee-info read back. Each
    was held while read-only, and goes on from its place."""
    return feed.catch_up, notices.catch_up, feed.read_back


def read_only_row(state: read_only.State) -> str:
    """Whether the roster is read-only, and by which switch, for the server status page: the reason is on the banner
    of every page."""
    if not state.read_only:
        return "no"
    by = " and ".join(name for name, on in (("the banner", state.by_banner), ("the file", state.by_file)) if on)
    return f"yes, by {by}"


@dataclasses.dataclass
class BannerQuery:
    reuse: int | None = None
    """A banner set before, whose message the form starts from."""


@ADMIN.route("/banner")
@quart_schema.validate_querystring(BannerQuery)
async def banner(query_args: BannerQuery) -> str:
    current = await roster_service.get_system_banner()
    draft = current
    # sqlite keys are signed 64-bit, and a larger one is an error before it is a miss
    if query_args.reuse is not None and 0 < query_args.reuse < 2**63:
        draft = await roster_service.get_system_banner_by_id(query_args.reuse) or current
    return await quart.render_template(
        "banner.html",
        current=current,
        draft_message=draft.message if draft else "",
        draft_read_only=draft.read_only if draft else False,
        history=await roster_service.get_system_banner_history(),
        state=await read_only.state(),
        flag_file=read_only.flag_file(),
        max_message=MAX_BANNER,
    )


@ADMIN.route("/banner", methods=["POST"])
@read_only.let_through
async def set_banner() -> werkzeug.wrappers.Response | tuple[str, int]:
    """Put a banner in force, or clear it. Allowed while the roster is read-only: it is how the roster is made
    writable. Made writable, it runs what was held at once (`_held`)."""
    if (await read_only.state()).by_file:
        # the file is for while the database is copied: a row written now could land in the copy that is left behind
        return f"{read_only.flag_file()} exists: remove it on the server before changing the banner.", 409
    form = await quart.request.form
    clear = form.get("action") == "clear"
    message = "" if clear else " ".join(form.get("message", "").split())
    if len(message) > MAX_BANNER:
        return f"The message is {len(message)} characters long, and the banner takes {MAX_BANNER} at most.", 422
    making_read_only = not clear and form.get("readonly") == "on"
    reader = await access.current_user()
    await roster_service.set_system_banner(message, making_read_only, reader.uid if reader else "")
    _LOGGER.warning("read-only: banner set by an admin; read-only %s", making_read_only)
    if not (await read_only.state()).read_only:
        for held in _held():
            quart.current_app.add_background_task(held)
    return quart.redirect(quart.url_for(".banner"))
