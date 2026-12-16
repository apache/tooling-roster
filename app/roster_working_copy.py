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

"""The roster's files: a working copy of its own, at
`roster.working_copy`, laid out as BAT's data directory - `committers/board/committee-info.txt` and `.yaml`, and
`incubator/podlings.xml` - which the deployment checks out. committee-info is read and written back as BAT's is, by
the same class (`app.committee_info_copy`): brought to head and locked for a write, its revisions pinned, both files
committed in one revision. And a commit to either, or to podlings.xml, heard on pubsub (`commit/svn`), takes the copy
to it, and the roster reads back an edit made round it, as BAT's own listener has it do in BAT.

Without `roster.working_copy` the roster has no files (`Nowhere`).
"""

from __future__ import annotations

import contextlib
import logging
import os
from typing import TYPE_CHECKING, Any, Final, NoReturn

from app import config
from app.committee_info_copy import (
    CI_TXT_FILENAME,
    CI_YAML_FILENAME,
    CommitteeInfoCopy,
    CommitteeInfoOutOfDateError,
)
from app.data_source import DataSourceType, SvnDataSource
from app.roster import working_copy

if TYPE_CHECKING:
    import pathlib
    from collections.abc import AsyncIterator, Mapping

    from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml

_LOGGER: Final = logging.getLogger(__name__)

TOPICS: Final[str] = "commit/svn"

_PRIVATE: Final[str] = "/private/svn/private"
_INCUBATOR: Final[str] = "/svn/asf/incubator/public/trunk/content"


class Apart:
    """`working_copy.Files` over the roster's own working copy, and the owner of its `CommitteeInfoCopy`."""

    def __init__(self, root: pathlib.Path) -> None:
        self.root = root
        committers = SvnDataSource.from_path("committers", root / "committers")
        incubator = SvnDataSource.from_path("incubator", root / "incubator")
        self._sources: dict[DataSourceType, SvnDataSource] = {
            DataSourceType.CI_TXT: SvnDataSource.from_path(
                f"committers/board/{CI_TXT_FILENAME}", self.ci_txt_path, committers
            ),
            DataSourceType.CI_YAML: SvnDataSource.from_path(
                f"committers/board/{CI_YAML_FILENAME}", self.ci_yaml_path, committers
            ),
            DataSourceType.PODLINGS_XML: SvnDataSource.from_path(
                "incubator/podlings.xml", root / "incubator" / "podlings.xml", incubator
            ),
        }
        self._committee_info = CommitteeInfoCopy(self)

    # --- what `CommitteeInfoCopy` asks of its owner ------------------------------------------------------------

    @property
    def ci_txt_path(self) -> pathlib.Path:
        return self.root / "committers" / "board" / CI_TXT_FILENAME

    @property
    def ci_yaml_path(self) -> pathlib.Path:
        return self.root / "committers" / "board" / CI_YAML_FILENAME

    def get_data_source(self, ds_type: DataSourceType) -> SvnDataSource:
        return self._sources[ds_type]

    async def update_data_source(self, ds_type: DataSourceType, *path_segments: str) -> None:
        await self._sources[ds_type].update(*path_segments)

    async def load_ci(self) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
        return await self._committee_info.load()

    # --- `working_copy.Files` ---------------------------------------------------------------------------------

    def path(self, file: working_copy.File) -> pathlib.Path:
        return self.ci_txt_path if file is working_copy.File.CI_TXT else self.ci_yaml_path

    @property
    def podlings_path(self) -> pathlib.Path:
        return self._sources[DataSourceType.PODLINGS_XML].path

    async def update_podlings(self) -> None:
        await self.update_data_source(DataSourceType.PODLINGS_XML)

    def for_update(self) -> contextlib.AbstractAsyncContextManager[tuple[CommitteeInfo, CommitteeInfoYaml]]:
        return self._committee_info.for_update()

    async def commit(self, contents: Mapping[working_copy.File, str], message: str) -> None:
        texts = {DataSourceType[file.name]: text for file, text in contents.items()}
        try:
            await self._committee_info.commit_files(texts, config.get().svn.user, message)
        except CommitteeInfoOutOfDateError as ex:
            raise working_copy.OutOfDateError(str(ex)) from ex

    # --- a commit heard on pubsub -----------------------------------------------------------------------------

    async def heard(self, payload: dict[str, Any]) -> bool:
        """A commit to committee-info, or to podlings.xml: the copy taken to it, and an edit made round the roster
        to committee-info read back (`feed.read_back`) - and whether it was committee-info, which the roles are read
        from. Any other commit is no file of the roster's."""
        from app.roster import feed

        if "commit" not in payload.get("pubsub_topics", []):
            return False
        where = str(payload.get("pubsub_path", ""))
        changed = {os.path.basename(path) for path in payload.get("commit", {}).get("changed", [])}
        if where.startswith(_PRIVATE) and changed & {CI_TXT_FILENAME, CI_YAML_FILENAME}:
            _LOGGER.info("roster: committee-info was committed to, reading it back")
            for name, ds_type in ((CI_TXT_FILENAME, DataSourceType.CI_TXT), (CI_YAML_FILENAME, DataSourceType.CI_YAML)):
                if name in changed:
                    await self.update_data_source(ds_type)
            await feed.read_back()
            return True
        if where.startswith(_INCUBATOR) and "podlings.xml" in changed:
            _LOGGER.info("roster: podlings.xml was committed to")
            await self.update_podlings()
        return False

    async def caught_up(self) -> None:
        """After a gap in pubsub's events: every file taken to head, and committee-info read back."""
        from app.roster import feed

        for ds_type in self._sources:
            await self.update_data_source(ds_type)
        await feed.read_back()


class NoFilesError(FileNotFoundError):
    """The roster has no working copy (`roster.working_copy` unset). A `FileNotFoundError`, so whatever reads the files
    answers as it does for files it cannot read (`bodies.READING_ERRORS`); a route it reaches otherwise answers 503
    (`app.api`)."""


class Nowhere:
    """`working_copy.Files` for an instance with no working copy (`roster.working_copy` unset): every file is missing,
    so whatever reads one answers as it does for files it cannot read (`bodies.READING_ERRORS`), and nothing is
    committed. As the directory with no LDAP reads nothing."""

    def path(self, file: working_copy.File) -> pathlib.Path:
        del file
        self._missing()

    @property
    def podlings_path(self) -> pathlib.Path:
        self._missing()

    async def update_podlings(self) -> None:
        return None

    async def load_ci(self) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
        self._missing()

    @contextlib.asynccontextmanager
    async def for_update(self) -> AsyncIterator[tuple[CommitteeInfo, CommitteeInfoYaml]]:
        self._missing()
        yield  # pragma: no cover - never reached, but makes this a generator

    async def commit(self, contents: Mapping[working_copy.File, str], message: str) -> None:
        del contents, message
        self._missing()

    @staticmethod
    def _missing() -> NoReturn:
        raise NoFilesError("the roster has no working copy: roster.working_copy is not set")
