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
"""What the roster does besides answering a request: the hourly catch-up on the board records feed and the notices,
the daily reading of its files, the pubsub topics it hears - the board records', its own for the notices, and svn's
commits to its files - and its first reading of its files and of the roles once it serves (`setup`).
"""

from __future__ import annotations

import asyncio
import logging
import pathlib
from typing import TYPE_CHECKING, Any, Final

import quart_tasks
from asfauthz.quart.service_http import RefusedError, UnavailableError

from app import optional, pubsub, read_only, roster_working_copy, serving
from app.roster import change_feed, feed, files, notices, roles, working_copy

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from asfquart.base import QuartApp

    from app.config import AppConfig

_LOGGER: Final = logging.getLogger(__name__)

TASKS: Final = quart_tasks.QuartTasks()

STALE_ROLES_SECONDS: Final = 60
"""How soon the roles are read again while `roles.stale`: a directory that restarted with the roster answers in a
minute, and until the accounts and the admins are read every check is a 503."""


async def read_stale_roles_again() -> None:
    """Until stopped: the roles read again every `STALE_ROLES_SECONDS` while `roles.stale`, and not otherwise - the
    hourly task and the changes heard read them then."""
    while True:
        await asyncio.sleep(STALE_ROLES_SECONDS)
        if not roles.stale():
            continue
        try:
            await roles.refresh()
        except Exception:
            # one reading that fails as nothing expected does not end the ones after it, nor leave the roles to the hour
            _LOGGER.exception("roster: the roles could not be read again")


def _then_the_roles[**P](heard: Callable[P, Awaitable[None]]) -> Callable[P, Awaitable[None]]:
    """`heard`, and then the roles read again, whatever it met: a change to the roster, or to committee-info read
    back, may be a new Secretary."""

    async def and_the_roles(*args: P.args, **kwargs: P.kwargs) -> None:
        try:
            await heard(*args, **kwargs)
        except asyncio.CancelledError:
            # the app is stopping, and reads the roles when it starts again: a call to the directory would hold it up
            raise
        except BaseException:
            await roles.refresh()
            raise
        await roles.refresh()

    return and_the_roles


@TASKS.cron("30 * * * *")
async def catch_up_and_read_the_roles_again() -> None:
    """Every hour, as BAT's `apply_board_records` does for the roster in BAT: catch up on the board records feed and
    send the notices, for the notification that never arrived. And read the roles again, whatever the catch-up met."""

    async def catch_up() -> None:
        # whatever the feed's catch-up meets, the notices still catch up, as `wake_consumers` has them in BAT
        try:
            await feed.catch_up()
        except (RefusedError, UnavailableError) as ex:
            level = logging.ERROR if isinstance(ex, RefusedError) else logging.WARNING
            _LOGGER.log(level, "the roster could not catch up on the board records feed: %s: %s", type(ex).__name__, ex)
        except Exception:
            _LOGGER.exception("the roster could not catch up on the board records feed")
        await notices.catch_up()

    await _then_the_roles(catch_up)()


@TASKS.cron("15 3 * * *")
@read_only.held
async def check_roster_against_the_files() -> None:
    """Once a day, as BAT's task of the same name: read the roster again from its files and round-trip them. Not
    while the roster is read-only: the reading writes the record, and the next day's reads what changed since."""
    await feed.reread()
    await files.round_trip()


def _heard(files_apart: roster_working_copy.Apart) -> Callable[[dict[str, Any]], Awaitable[None]]:
    """A commit heard on svn's topic: the roles read again only where it was to committee-info, which they are read
    from - not after every commit anywhere in the Foundation's svn."""

    async def heard(payload: dict[str, Any]) -> None:
        if await files_apart.heard(payload):
            await roles.refresh()

    return heard


def _listeners(
    app_config: AppConfig, files_of: roster_working_copy.Apart | roster_working_copy.Nowhere
) -> list[pubsub.PubSubListener]:
    """The board records' topic, the roster's own for its notices, and svn's commits to its files where it has a
    working copy; none without pubsub. Each change of the roster's, and each commit to committee-info, reads the roles
    again."""
    if not app_config.is_pubsub_configured():
        return []
    server = optional.unwrap(app_config.pubsub)
    listeners = [
        feed.listener(feed.CONSUMER, _then_the_roles(feed.catch_up), server),
        change_feed.listener(notices.CONSUMER, _then_the_roles(notices.catch_up), server),
    ]
    if isinstance(files_of, roster_working_copy.Apart):
        listeners.append(
            pubsub.PubSubListener(
                "roster: its files",
                server,
                roster_working_copy.TOPICS,
                _heard(files_of),
                _then_the_roles(files_of.caught_up),
            )
        )
    return listeners


def _files(app_config: AppConfig) -> roster_working_copy.Apart | roster_working_copy.Nowhere:
    """The roster's working copy (`roster.working_copy`), or none."""
    if app_config.roster.working_copy is None:
        _LOGGER.warning("roster: roster.working_copy is not set, and the roster has no files")
        return roster_working_copy.Nowhere()
    return roster_working_copy.Apart(pathlib.Path(app_config.roster.working_copy))


def setup(quart_app: QuartApp, app_config: AppConfig, test_environment: bool) -> None:
    """The tasks, unless under test, which runs each itself; the files the roster reads and writes; and once the app
    serves, the first reading and the listeners."""
    if not test_environment:
        TASKS.init_app(quart_app)
    files_of = _files(app_config)
    working_copy.use(files_of)
    # a change the roster makes wakes its notices in this process, while nothing is announced on its topic, and reads
    # the roles again: it may be a new Secretary
    change_feed.wake_on_change(notices.CONSUMER, _then_the_roles(notices.catch_up))

    async def read() -> None:
        # every file taken to head, and what was committed round the roster while it did not listen read back, before
        # the roles are read from it - as BAT's startup takes its working copy to head first
        try:
            if isinstance(files_of, roster_working_copy.Apart):
                await files_of.caught_up()
        finally:
            await roles.refresh()

    @quart_app.before_serving
    async def read_and_listen() -> None:
        # Read once the app serves, and not before: BAT core and the directory check the JWT of a request the roster
        # makes against the keys it serves, which it cannot serve while this hook holds the startup. Until the roles
        # are read, a check answers 503 (`roles.RolesUnreadError`). Quart's background tasks, stopped before the
        # database closes (`app.serving`)
        quart_app.add_background_task(read)
        quart_app.add_background_task(serving.until_shutdown(quart_app, read_stale_roles_again))
        for listener in _listeners(app_config, files_of):
            quart_app.add_background_task(serving.until_shutdown(quart_app, listener.start))
