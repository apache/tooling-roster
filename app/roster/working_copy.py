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

"""The files the roster reads and writes - committee-info.txt and committee-info.yaml, and the Incubator's
podlings.xml - asked here, and never of BAT core (#1228). Whoever runs the roster says where they are (`use`):
in BAT's process, BAT's own working copy (`app.roster_files`), so that there is one checkout and one lock on
committee-info; a roster that runs apart, a working copy of its own.
"""

from __future__ import annotations

import enum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import contextlib
    import pathlib
    from collections.abc import Mapping

    from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml


class File(enum.Enum):
    """The two files of committee-info, by the name each has in svn."""

    CI_TXT = "committee-info.txt"
    CI_YAML = "committee-info.yaml"


class OutOfDateError(Exception):
    """svn refused a commit of committee-info as out of date: it was committed to after `for_update` brought it
    to head, and nothing of the commit landed."""


class Files(Protocol):
    def path(self, file: File) -> pathlib.Path:
        """Where the working copy holds `file`."""
        ...

    @property
    def podlings_path(self) -> pathlib.Path:
        """Where the working copy holds podlings.xml, which it may not."""
        ...

    async def update_podlings(self) -> None:
        """podlings.xml brought to head. A failure is a warning, and the copy stays as it was."""
        ...

    async def load_ci(self) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
        """committee-info as the working copy has it, for a read."""
        ...

    def for_update(self) -> contextlib.AbstractAsyncContextManager[tuple[CommitteeInfo, CommitteeInfoYaml]]:
        """committee-info at head, for a read that will be written back: nobody else writes it until the block
        ends, and a commit landing in between is refused as out of date rather than reverted."""
        ...

    async def commit(self, contents: Mapping[File, str], message: str) -> None:
        """Commit each file's new text in one commit. `OutOfDateError` where svn refused it as out of date."""
        ...


_USED: list[Files] = []


def use(files: Files) -> None:
    """Have the roster read and write its files through `files` from now on."""
    _USED[:] = [files]


def get() -> Files:
    """The files the roster reads and writes. Raises where nothing has said where they are."""
    if not _USED:
        raise RuntimeError("nothing has said where the roster's files are: app.roster.working_copy.use")
    return _USED[0]
