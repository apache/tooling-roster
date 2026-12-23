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

"""Whether the roster is read-only, why, and what the banner on every page says. Taken from the directory's switch
(apache/tooling-directory#89, itself from the Board Agenda Tool's, apache/tooling-agenda#1190), for the steps of the
migration that move a write from one place to another (apache/tooling-migration#8): the flip of `roster.of_record`,
and the copy of the database.

Two switches, either of which makes the roster read-only. The banner an admin sets on `/admin/banner`, stored in the
roster's database, and a file named `read-only` in the state directory, whose text is the reason. The file is for an
operator on the server, where the page cannot be reached - while the database is copied, say. Neither needs a
deployment, and neither is cached: each question reads both, so a switch holds from the next request on.

While read-only, a request that would change something is refused before it starts (`refuse_writes`), and a job that
writes does not run (`held`): the catch-ups on the board records feed and on the roster's own changes, the reading
back of committee-info, and the daily reading of the files. Each catch-up waits at its place, to go on from it once
the roster is writable again. Under every gate, the record is not saved (`app.roster.store`) and committee-info is
not committed (`app.roster.files.commit`) whatever asks: a job the switch meets half way stops there (`held`).
Reading goes on: the pages, the API's answers, and the roles.

The database is lent (`read_banner_from`) rather than read here, so that this module reads no database of its own.
"""

from __future__ import annotations

import dataclasses
import functools
import logging
from typing import TYPE_CHECKING, Any, Final

import quart

from app import config

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Awaitable, Callable

_LOGGER: Final = logging.getLogger(__name__)

FLAG_FILE: Final = "read-only"
"""The file in the state directory that makes the roster read-only while it exists."""

DEFAULT_REASON: Final = (
    "The roster is read-only for now. Nothing can be changed until an administrator switches it back."
)
"""The reason given where neither switch gave one: the file was empty, or the admin wrote no message."""

_MAX_REASON: Final = 1000
"""What is read of the file, at most: it goes into the banner on every page, and into every refusal."""

SAFE_METHODS: Final = frozenset({"GET", "HEAD", "OPTIONS"})


class ReadOnlyError(Exception):
    """A write that reached the record or committee-info while the roster is read-only, past every gate in front of
    it."""


@dataclasses.dataclass(frozen=True)
class Banner:
    """The banner an admin set: a message, and whether the roster is read-only while it is up."""

    message: str = ""
    read_only: bool = False


@dataclasses.dataclass(frozen=True)
class State:
    """What both switches say together."""

    read_only: bool
    message: str
    """The banner's text: while read-only the reason, and otherwise the admin's notice, empty for none."""
    by_file: bool
    by_banner: bool


type BannerSource = Callable[[], Awaitable[Banner]]

_SOURCE: list[BannerSource] = []


def read_banner_from(source: BannerSource) -> None:
    """Have `state` ask `source` for the banner. `app.webapp` lends the roster's database at startup; without it,
    only the file is read. Lending again replaces what was lent: an app is made more than once in one process, once
    per test."""
    _SOURCE[:] = [source]


def flag_file() -> pathlib.Path:
    return config.get().base.state_dir_path / FLAG_FILE


def _read_flag_file() -> str | None:
    """The file's text, stripped, or None while there is no file. A file that is there but cannot be read - an
    operator's, made as root with umask 077 - still makes the roster read-only, with no reason of its own."""
    path = flag_file()
    try:
        with path.open(encoding="utf-8", errors="replace") as file:
            return file.read(_MAX_REASON).strip()
    except FileNotFoundError:
        return None
    except OSError:
        _LOGGER.exception("read-only: %s is there but cannot be read; the roster is read-only all the same", path)
        return ""


async def state() -> State:
    """Both switches, read now. The file wins, and while it is there the database is not read: it is there while the
    database is copied, when a read of it may fail. Without the file, raises where the banner cannot be read: a gate
    that cannot tell whether the roster is read-only refuses, rather than letting a write through."""
    from_file = _read_flag_file()
    if from_file is not None:
        return State(read_only=True, message=from_file or DEFAULT_REASON, by_file=True, by_banner=False)
    banner = await _SOURCE[0]() if _SOURCE else Banner()
    if not banner.read_only:
        return State(read_only=False, message=banner.message, by_file=False, by_banner=False)
    return State(read_only=True, message=banner.message or DEFAULT_REASON, by_file=False, by_banner=True)


async def refusal() -> str | None:
    """The reason a write is refused now, or None while the roster is writable."""
    current = await state()
    return current.message if current.read_only else None


async def refuse_to_write() -> None:
    """Raise `ReadOnlyError` while the roster is read-only: the backstop under a write that no gate stopped."""
    reason = await refusal()
    if reason is not None:
        raise ReadOnlyError(reason)


def let_through(func: Any) -> Any:
    """Mark a route that `refuse_writes` lets through while the roster is read-only: a POST that changes nothing - a
    preview, a reading - or the switch itself, which would otherwise lock itself on. tests/roster/test_read_only.py
    lists them, so that another is not added unseen."""
    func.let_through = True
    return func


async def refuse_writes() -> quart.Response | None:
    """For a `before_request`: the refusal of a request that would change something while the roster is read-only, or
    None to let it through. A request is taken to change something by its method, but for a route marked
    `let_through`. The refusal is the reason as text."""
    if quart.request.method in SAFE_METHODS:
        return None
    view = quart.current_app.view_functions.get(quart.request.endpoint or "")
    if getattr(view, "let_through", False):
        return None
    reason = await refusal()
    if reason is None:
        return None
    _LOGGER.info("read-only: refused %s %s", quart.request.method, quart.request.path)
    return _refused(reason)


async def answer_past_the_gate(error: ReadOnlyError) -> quart.Response:
    """For an error handler: a write a backstop stopped where a request was let through - a read of the record never
    seeded, which seeds it. 503 with the reason, as the gate answers, rather than a 500."""
    _LOGGER.info("read-only: stopped %s %s past the gate", quart.request.method, quart.request.path)
    return _refused(str(error))


def _refused(reason: str) -> quart.Response:
    return quart.Response(reason + "\n", 503, content_type="text/plain; charset=utf-8")


def held[**P](job: Callable[P, Awaitable[Any]]) -> Callable[P, Awaitable[None]]:
    """`job`, which writes, made to do nothing while the roster is read-only. Its next run, or the next announcement,
    is when it tries again: a catch-up reads its log from where it last stopped, and a scheduled job asks again on
    its schedule. A run the switch meets half way stops where a backstop raised (`ReadOnlyError`), and is logged as
    read-only rather than as a failure: it is the switch doing what it is for."""

    @functools.wraps(job)
    async def unless_read_only(*args: P.args, **kwargs: P.kwargs) -> None:
        name = f"{job.__module__}.{job.__qualname__}"
        reason = await refusal()
        if reason is not None:
            _LOGGER.info("read-only: %s held back until the roster is writable again (%s)", name, reason)
            return
        try:
            await job(*args, **kwargs)
        except ReadOnlyError as ex:
            _LOGGER.info("read-only: %s stopped half way, the roster is read-only since it began (%s)", name, ex)

    unless_read_only.held = True  # type: ignore[attr-defined]
    return unless_read_only
