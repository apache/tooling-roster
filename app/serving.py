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

"""Work the app runs while it serves, stopped before what it uses closes.

At shutdown Quart sets `shutdown_event`, waits for its background tasks - and cancels them after
`BACKGROUND_TASK_SHUTDOWN_TIMEOUT` and waits again - and only then runs `after_serving`, where the
databases close. asfquart's `add_runner` cancels its tasks after that, and does not wait: a task cut
off in a database write then left its connection to a disposed engine, whose close never finished
(#1198). So what the app starts runs as Quart's background tasks: one that ends by itself as one,
and one that runs until it is stopped through `until_shutdown`.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from asfquart.base import QuartApp


def until_shutdown(quart_app: QuartApp, work: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
    """`work`, a task that runs until it is stopped, stopped once the app begins to shut down: cancelled
    and waited for while Quart waits for its background tasks, and so before the databases close. An
    error that ends `work` first is raised, for Quart to log as it logs any background task's."""

    async def run_until_shutdown() -> None:
        working = asyncio.ensure_future(work())
        # Quart types it by a protocol of `set` and `is_set`; what it makes is its `event_class`, `asyncio.Event`
        shutdown = cast("asyncio.Event", quart_app.shutdown_event)
        stopping = asyncio.ensure_future(shutdown.wait())
        try:
            await asyncio.wait({working, stopping}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            stopping.cancel()
            if not working.done():
                working.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await working
        if not working.cancelled():
            working.result()

    return run_until_shutdown
