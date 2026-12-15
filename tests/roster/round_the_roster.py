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

"""The roster of record over its working copy (`committee_info`), and an edit to committee-info made round it - by
Whimsy, by hand - committed from a checkout of the repository of its own, as somebody else commits it. What BAT's
tests of the roster service shared (tests/roster/test_roster_service.py there, `CommitteeInfoCopy`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from app import config
from app.roster import feed, files, store
from tests.roster.conftest import svn

if TYPE_CHECKING:
    import pathlib

    from app.roster.working_copy import File


class CommitteeInfoCopy:
    """committee-info.txt and .yaml as the roster's working copy holds them, and as somebody else commits them."""

    def __init__(self, working_copy: pathlib.Path, repository: str, elsewhere: pathlib.Path) -> None:
        self.working_copy = working_copy
        self.repository = repository
        self.elsewhere = elsewhere

    def path(self, file: File) -> pathlib.Path:
        """Where the roster's working copy holds `file`."""
        return self.working_copy / "committers" / "board" / file.value

    def text(self, file: File) -> str:
        return self.path(file).read_text(encoding="utf-8")

    def edit_round_the_roster(self, file: File, old: str, new: str) -> None:
        """`old` made `new` in `file` at head, and committed from a checkout that is not the roster's: the roster's
        working copy has it once it is brought to head."""
        if self.elsewhere.exists():
            svn("svn", "update", "-q", str(self.elsewhere))
        else:
            svn("svn", "checkout", "-q", f"{self.repository}/committers/board", str(self.elsewhere))
        path = self.elsewhere / file.value
        text = path.read_text(encoding="utf-8")
        assert old in text, f"nothing to edit: {old!r}"
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
        svn("svn", "commit", "-q", str(self.elsewhere), "-m", "an edit made round the roster")


@pytest.fixture
async def committee_info(running_app, monkeypatch, working_copy, repository, tmp_path) -> CommitteeInfoCopy:
    """The roster of record, committing committee-info to its working copy - which starts as the record renders it,
    committed, so nothing is read back until a test changes it round the roster."""
    monkeypatch.setattr(config.get().roster, "reporting_section", False)
    monkeypatch.setattr(config.get().roster, "of_record", True)
    copy = CommitteeInfoCopy(working_copy, repository, tmp_path / "elsewhere")

    async with running_app.app_context():
        async with store.LOCK:
            roster = await feed.ensure_seeded()
        for file, text in (await files.rendered(roster)).items():
            copy.path(file).write_text(text, encoding="utf-8")
        svn("svn", "commit", "-q", str(working_copy / "committers"), "-m", "committee-info as the record renders it")
        svn("svn", "update", "-q", str(working_copy / "committers"))
        assert await files.differences(roster) == {}, "the copy is not what the record renders"
    return copy
