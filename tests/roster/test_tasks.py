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
"""What the roster starts besides its routes (`app.tasks`): its files taken to head and read back at its start, then
its roles; a change of the roster waking the notices and the roles; the pubsub topics it hears, and what each reads;
its hourly and daily tasks; and no files at all where it has no working copy. As BAT's tests of the roster alone
had them (apache/tooling-agenda, tests/roster/test_roster_app.py)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from unittest import mock

import pytest

from app import config as app_config_module
from app import roster_working_copy, tasks
from app.roster import bodies, change_feed, feed, files, notices, roles
from app.roster import working_copy as the_files

if TYPE_CHECKING:
    import pathlib


@pytest.fixture
def done(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What the roster did, in order, with nothing reached beyond this process. Asked before the app starts."""
    found: list[str] = []

    def recording(what: str, result: Any = None) -> Any:
        async def record(*_args: Any, **_kwargs: Any) -> Any:
            found.append(what)
            return result

        return record

    monkeypatch.setattr(roles, "refresh", recording("roles"))
    monkeypatch.setattr(roster_working_copy.Apart, "caught_up", recording("files to head and read back"))
    monkeypatch.setattr(notices, "catch_up", recording("notices"))
    monkeypatch.setattr(feed, "reread", recording("reread"))
    monkeypatch.setattr(files, "round_trip", recording("round trip"))
    monkeypatch.setattr(change_feed, "WOKEN", {})
    return found


async def _until(done: list[str], what: str) -> None:
    for _ in range(500):
        if what in done:
            return
        await asyncio.sleep(0.01)


async def test_at_its_start_the_roster_takes_its_files_to_head_then_reads_its_roles(
    done, running_app, working_copy: pathlib.Path
) -> None:
    await _until(done, "roles")

    assert done == ["files to head and read back", "roles"]
    files_used = the_files.get()
    assert isinstance(files_used, roster_working_copy.Apart)
    assert files_used.path(the_files.File.CI_TXT).parent.parent.parent == working_copy

    # a change the roster makes, while nothing is announced on its topic
    await change_feed.WOKEN[notices.CONSUMER]()
    assert done[2:] == ["notices", "roles"]


async def test_without_a_working_copy_the_roster_has_no_files(done, monkeypatch, running_app) -> None:
    """`roster.working_copy` unset: what reads the files answers as for files it cannot read."""
    monkeypatch.setattr(app_config_module.get().roster, "working_copy", None)
    tasks.setup(running_app, app_config_module.get(), test_environment=True)

    files_used = the_files.get()
    assert isinstance(files_used, roster_working_copy.Nowhere)
    with pytest.raises(bodies.READING_ERRORS):
        await files_used.load_ci()
    with pytest.raises(bodies.READING_ERRORS):
        files_used.path(the_files.File.CI_TXT).read_text()
    with pytest.raises(FileNotFoundError):
        await files_used.commit({the_files.File.CI_TXT: "a\n"}, "nowhere to commit")


_SERVER = app_config_module.PubSubConfig(url="https://pubsub.invalid", user="roster", passwd="")


def _listeners(files_of: roster_working_copy.Apart | roster_working_copy.Nowhere) -> dict[str, Any]:
    configured = mock.Mock(is_pubsub_configured=lambda: True, pubsub=_SERVER)
    return {listener.name: listener for listener in tasks._listeners(configured, files_of)}


async def test_it_hears_the_board_records_its_own_changes_and_the_commits_to_its_files(done, working_copy) -> None:
    heard = _listeners(roster_working_copy.Apart(working_copy))

    assert sorted(listener.topics for listener in heard.values()) == sorted(
        [
            feed.listener(feed.CONSUMER, feed.catch_up, _SERVER).topics,
            change_feed.listener(notices.CONSUMER, notices.catch_up, _SERVER).topics,
            "commit/svn",
        ]
    )


async def test_without_a_working_copy_it_hears_no_commits(done) -> None:
    heard = _listeners(roster_working_copy.Nowhere())

    assert "roster: its files" not in heard
    assert len(heard) == 2


@pytest.mark.parametrize(("matched", "expected"), [(True, ["roles"]), (False, [])])
async def test_a_commit_reads_the_roles_again_only_where_it_was_to_committee_info(
    done, working_copy, monkeypatch, matched: bool, expected: list[str]
) -> None:
    """Not after every commit anywhere in the Foundation's svn: each would ask the directory for every account."""
    apart = roster_working_copy.Apart(working_copy)

    async def heard(_payload: dict[str, Any]) -> bool:
        return matched

    monkeypatch.setattr(apart, "heard", heard)

    await _listeners(apart)["roster: its files"]._handle({"pubsub_topics": ["commit"]})

    assert done == expected


async def test_the_hour_s_notices_go_out_whatever_the_feed_s_catch_up_met(done, monkeypatch) -> None:
    async def broken() -> None:
        raise RuntimeError("the database is locked")

    monkeypatch.setattr(feed, "catch_up", broken)

    await tasks.catch_up_and_read_the_roles_again()

    assert done == ["notices", "roles"]


async def test_once_a_day_it_reads_its_files_again_and_round_trips_them(done) -> None:
    await tasks.check_roster_against_the_files()

    assert done == ["reread", "round trip"]
