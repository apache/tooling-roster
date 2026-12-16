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

"""A lock a module can hold for its life, which every event loop may take.

An `asyncio.Lock()` made at import binds to the first loop that has to wait on it, and raises
`RuntimeError: ... is bound to a different event loop` on any other. The application runs one loop for
its life, but the tests give each test a loop of its own: a module-level lock one test waited on is a
lock the next test cannot take, and one a test left held is held for every later test. A `LoopLock` is
one `asyncio.Lock` per running loop, made when that loop first asks, so the application sees a single
lock and each test a fresh one. `tests/test_loop_lock.py` refuses a module-level asyncio primitive.
"""

from __future__ import annotations

import asyncio
import weakref
from typing import Any, Final


class LoopLock:
    """An `asyncio.Lock` for each running loop, used as one: `async with LOCK:`, `acquire`, `release`,
    `locked`.

    Weak keys, but a loop that ever waited on its lock is kept anyway: waiting binds the lock to the loop
    (`_loop`), so the value holds its own key. That keeps at most one closed loop for each test that
    waited on a given `LoopLock`, and in production, which runs one loop for its life, nothing it would
    not hold anyway."""

    def __init__(self) -> None:
        self._locks: Final[weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]] = (
            weakref.WeakKeyDictionary()
        )

    def _lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        lock = self._locks.get(loop)
        if lock is None:
            lock = self._locks[loop] = asyncio.Lock()
        return lock

    async def acquire(self) -> bool:
        return await self._lock().acquire()

    def release(self) -> None:
        self._lock().release()

    def locked(self) -> bool:
        return self._lock().locked()

    async def __aenter__(self) -> None:
        await self.acquire()

    async def __aexit__(self, *exc_info: Any) -> None:
        self.release()
