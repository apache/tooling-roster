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

"""The roster on its own: what its configuration needs, the roles it gives (`app.roster.roles`), and the working copy
of its own it reads and writes its files in (`app.roster_working_copy`). What it starts besides its routes is
`tests/roster/test_tasks.py`'s."""

from __future__ import annotations

import pathlib
from typing import Any

import pydantic
import pytest
from asfauthz.quart.service_http import RefusedError, UnavailableError
from asfauthz.roles import Role
from asfauthz.service_identity import ROSTER

from app import config, roster_working_copy
from app.directory import client as directory
from app.roster import bodies, feed, roles, working_copy
from app.roster.record import VACANT
from tests.roster.conftest import svn as _svn

APART: dict[str, Any] = {
    "agenda": {"url": "https://agenda.example"},
    "directory": {"url": "https://directory.example"},
    "board_records": {"url": "https://agenda.example"},
    "roster": {"working_copy": "/srv/roster"},
}


def test_the_roster_alone_acts_publishes_and_runs_as_the_roster() -> None:
    configured = config.AppConfig.model_validate(APART)

    assert configured.identity == ROSTER
    assert configured.hosted() == [ROSTER]
    assert configured.runs_here("app.roster.api.record")


@pytest.mark.parametrize(
    ("change", "refused"),
    [
        ({"agenda": {}}, "agenda.url"),
        ({"directory": {}}, "directory.url"),
        ({"board_records": {}}, "board_records.url"),
    ],
)
def test_the_roster_alone_needs_the_others_urls(change, refused) -> None:
    with pytest.raises(pydantic.ValidationError, match=refused.replace(".", r"\.")):
        config.AppConfig.model_validate(APART | change)


# --- the roles ------------------------------------------------------------------------------------


def _current(*offices: tuple[str, str | None]) -> dict[str, Any]:
    return {"bodies": [{"name": name, "holder": holder} for name, holder in offices]}


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """What the directory and the roster's own bodies answer the roles with - an exception raised as it is - and
    the roles read before cleared."""
    said: dict[str, Any] = {
        "groups": {"infrastructure-root": ["bob"], "tooling": ["mia"]},
        "known": {uid: directory.Person(uid=uid, name=None, mail=()) for uid in ("bob", "mia", "sec", "zed")},
        "current": _current(("Secretary", "sec"), ("Assistant Secretary", VACANT), ("Treasurer", "zed")),
    }

    async def group_members(group: str) -> list[str]:
        if isinstance(said["groups"], Exception):
            raise said["groups"]
        return said["groups"][group]

    async def known() -> dict[str, directory.Person]:
        if isinstance(said["known"], Exception):
            raise said["known"]
        return said["known"]

    class Current:
        def __init__(self, document: dict[str, Any]) -> None:
            self._document = document

        def document(self) -> dict[str, Any]:
            return self._document

    async def current(**_kwargs: Any) -> Current:
        if isinstance(said["current"], Exception):
            raise said["current"]
        return Current(said["current"])

    monkeypatch.setattr(directory, "group_members", group_members)
    monkeypatch.setattr(directory, "known", known)
    monkeypatch.setattr(bodies, "current", current)
    monkeypatch.setattr(roles, "_READ", roles._Read())
    return said


def _held(uid: str) -> set[str]:
    return {role.name for role in Role if roles.roles().holds(uid, role)}


async def test_the_roles_are_the_directory_s_admins_and_the_holders_of_the_secretary_s_offices(answers) -> None:
    with pytest.raises(roles.RolesUnreadError):
        roles.roles().knows("bob")  # before the first reading nobody can be said to be anybody, or nobody
    assert roles.stale()

    await roles.refresh()

    assert not roles.stale()

    assert _held("bob") == {"ADMIN"} and _held("mia") == {"ADMIN"}
    assert _held("sec") == {"SECRETARY"}
    assert _held("zed") == set() and roles.roles().knows("zed"), "an account, holding neither"
    assert not roles.roles().knows("nobody")
    assert not roles.roles().knows(VACANT), "the vacancy is nobody"


@pytest.mark.parametrize("failure", [UnavailableError("not read yet"), RefusedError(403, "no")])
async def test_a_part_that_cannot_be_read_keeps_what_was_read_last(answers, failure) -> None:
    await roles.refresh()
    answers["groups"] = failure
    answers["known"] = failure
    answers["current"] = bodies.committee_info.ReadingError("two rows that are one body")

    await roles.refresh()

    assert _held("bob") == {"ADMIN"} and _held("sec") == {"SECRETARY"} and roles.roles().knows("zed")


_UNANSWERED = UnavailableError("the directory answered 503")
_REFUSED = RefusedError(401, "Unauthorized")
_UNREADABLE = bodies.committee_info.ReadingError("two rows that are one body")


@pytest.mark.parametrize(
    ("part", "failure", "soon"),
    [
        ("groups", _UNANSWERED, True),
        ("known", _UNANSWERED, True),
        ("groups", _REFUSED, False),
        ("known", _REFUSED, False),
        ("current", _UNREADABLE, False),
    ],
    ids=["admins unanswered", "accounts unanswered", "admins refused", "accounts refused", "files unreadable"],
)
async def test_a_part_once_read_is_read_again_soon_only_where_the_directory_did_not_answer(
    answers, part, failure, soon
) -> None:
    """A directory that did not answer may in a minute. A refusal is the deployment's to put right, and files that
    cannot be read are read again within the hour: read again every minute, either would log as often, for nothing."""
    await roles.refresh()
    answers[part] = failure

    await roles.refresh()

    assert roles.stale() is soon


@pytest.mark.parametrize("part", ["groups", "known"], ids=["admins", "accounts"])
@pytest.mark.parametrize("failure", [_UNANSWERED, _REFUSED], ids=["unanswered", "refused"])
async def test_until_the_accounts_and_the_admins_are_read_once_nobody_is_said_to_be_anybody(
    answers, part, failure
) -> None:
    """The rest read, this part never: a check is still `RolesUnreadError`, and not None for nobody - a 403 would tell
    an ASF member, or an admin, they may not, when the roster could not ask. Read again soon, refused or not."""
    answers[part] = failure

    await roles.refresh()

    assert roles.stale()
    with pytest.raises(roles.RolesUnreadError):
        roles.roles().knows("bob")


# --- the working copy of its own -----------------------------------------------------------------


@pytest.fixture
def apart(working_copy: pathlib.Path, repository: str) -> tuple[roster_working_copy.Apart, str]:
    """The roster's working copy of its own, over a repository of the fixture's files; and the repository's url."""
    return roster_working_copy.Apart(working_copy), repository


def _commit_round_the_roster(url: str, tmp_path: pathlib.Path, path: str, line: str) -> None:
    other = tmp_path / "other"
    _svn("svn", "checkout", "-q", url, str(other))
    edited = other / path
    edited.write_text(edited.read_text(encoding="utf-8") + line, encoding="utf-8")
    _svn("svn", "commit", "-q", str(other), "-m", "an edit made round the roster")


async def test_the_working_copy_of_its_own_reads_and_commits_both_files_in_one_revision(app, apart, tmp_path) -> None:
    files, url = apart
    del app

    ci_text, _ci_yaml = await files.load_ci()
    async with files.for_update():
        await files.commit({working_copy.File.CI_TXT: "a\n", working_copy.File.CI_YAML: "b\n"}, "both at once")

    assert ci_text.committees
    assert _svn("svn", "cat", f"{url}/committers/board/committee-info.txt") == "a\n"
    assert files.path(working_copy.File.CI_YAML).read_text(encoding="utf-8") == "b\n", "the copy is taken to it"
    log = _svn("svn", "log", "-q", url)
    assert log.count("\nr") == 2, "the import and one commit"


async def test_a_commit_round_it_under_a_write_is_the_roster_s_out_of_date(app, apart, tmp_path) -> None:
    files, url = apart
    del app

    async with files.for_update():
        _commit_round_the_roster(url, tmp_path, "committers/board/committee-info.txt", "elsewhere\n")
        await files.update_data_source(roster_working_copy.DataSourceType.CI_TXT)

        with pytest.raises(working_copy.OutOfDateError):
            await files.commit({working_copy.File.CI_TXT: "a write on the revision it read\n"}, "x")

    assert _svn("svn", "cat", f"{url}/committers/board/committee-info.txt").endswith("elsewhere\n")


@pytest.mark.parametrize(
    ("where", "changed", "read_back"),
    [
        ("/private/svn/private/committers", "committers/board/committee-info.txt", True),
        ("/private/svn/private/committers", "committers/board/calendar.txt", False),
        ("/svn/asf/incubator/public/trunk/content", "content/podlings.xml", False),
        ("/svn/asf/infrastructure/site", "content/foundation/board/committee-info.txt", False),
    ],
)
async def test_a_commit_heard_takes_the_copy_to_it_and_reads_committee_info_back(
    app, apart, tmp_path, monkeypatch, where: str, changed: str, read_back: bool
) -> None:
    files, url = apart
    del app
    read: list[str] = []

    async def reading_back() -> None:
        read.append("read back")

    monkeypatch.setattr(feed, "read_back", reading_back)
    name = pathlib.Path(changed).name
    in_copy = "incubator/podlings.xml" if name == "podlings.xml" else f"committers/board/{name}"
    if (files.root / in_copy).exists() and where.startswith(("/private", "/svn/asf/incubator")):
        _commit_round_the_roster(url, tmp_path, in_copy, "<!-- elsewhere -->\n")

    await files.heard({"pubsub_topics": ["commit"], "pubsub_path": where, "commit": {"changed": [changed]}})

    assert read == (["read back"] if read_back else [])
    if where.startswith(("/private", "/svn/asf/incubator")) and name != "calendar.txt":
        assert (files.root / in_copy).read_text(encoding="utf-8").endswith("<!-- elsewhere -->\n"), "taken to it"
