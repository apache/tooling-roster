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

"""Where the roster's files are (`app.roster.working_copy`): said by whoever runs it - here a working copy of its own
(`app.roster_working_copy`) - with a refusal of a commit as out of date read as the roster's."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app import committee_info_copy, roster_working_copy
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import files
from app.roster import working_copy as the_files

if TYPE_CHECKING:
    import pathlib


def test_where_nothing_says_where_the_files_are_asking_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(the_files, "_USED", [])

    with pytest.raises(RuntimeError, match="nothing has said where the roster's files are"):
        the_files.get()


async def test_the_roster_reads_its_own_working_copy(running_app, working_copy: pathlib.Path) -> None:
    async with running_app.app_context():
        its_own = the_files.get()
        ci_txt = working_copy / "committers" / "board" / "committee-info.txt"

        assert isinstance(its_own, roster_working_copy.Apart)
        assert its_own.path(the_files.File.CI_TXT) == ci_txt
        assert its_own.path(the_files.File.CI_YAML) == working_copy / "committers" / "board" / "committee-info.yaml"
        parser = CommitteeInfoParser(ci_txt)
        assert await its_own.load_ci() == (await parser.parse_txt(), await parser.parse_yaml())


async def test_svn_refusing_a_commit_as_out_of_date_is_the_roster_s_out_of_date(running_app, monkeypatch) -> None:
    """The write made again reads the commit that landed under it back (`files.again_if_out_of_date`): the roster
    tells an out-of-date refusal from any other failure by its own class, not the working copy's."""
    async with running_app.app_context():

        async def refused(_contents: object, _asf_id: str, _message: str) -> None:
            raise committee_info_copy.CommitteeInfoOutOfDateError(1, "svn: E160024: resource out of date")

        monkeypatch.setattr(the_files.get()._committee_info, "commit_files", refused)

        with pytest.raises(the_files.OutOfDateError):
            await the_files.get().commit({the_files.File.CI_TXT: "text"}, "a message")

        roster = await files.store.load()
        monkeypatch.setattr(files, "rendered", _rendered_otherwise)
        monkeypatch.setattr(files.config.get().roster, "of_record", True)
        with pytest.raises(files.OutOfDateError):
            await files.sync(roster, "a message")


async def _rendered_otherwise(_roster: object) -> dict[the_files.File, str]:
    return {the_files.File.CI_TXT: "a rendering the working copy does not hold\n"}


async def test_reading_the_register_brought_up_to_date_asks_the_working_copy_first(monkeypatch, tmp_path) -> None:
    """A roster that runs apart has nothing else to bring its copy of podlings.xml to head."""
    from app.roster import podlings

    asked: list[str] = []

    class Files:
        podlings_path = tmp_path / "podlings.xml"

        async def update_podlings(self) -> None:
            asked.append("update")

    monkeypatch.setattr(the_files, "get", Files)

    with pytest.raises(podlings.UnreadableError):
        await podlings.read(update=True)
    assert asked == ["update"]

    with pytest.raises(podlings.UnreadableError):
        await podlings.read(update=False)
    assert asked == ["update"], "not brought up to date where it is not asked to be"
