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

"""A working copy of committee-info.txt and committee-info.yaml, read and written back: the copy brought to head and
locked for a write, the revisions it read pinned so that a commit landing under it is refused rather than reverted,
and both files committed in one revision. BAT's `DataBundle` holds one over its own working copy. A roster that runs
apart is to hold one over a working copy of its own, from the process that starts it, so that there is one
implementation of the subtlest part; it moves out of BAT core with `app.svn` and `app.data_source` when the roster
leaves this repository."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import pathlib
from typing import TYPE_CHECKING, Final, Protocol

import aiofiles

from app import svn
from app.committee_info_file.parser import CommitteeInfoParser
from app.committee_info_file.serializer import unread_in_txt, unread_in_yaml
from app.data_source import DataSourceType, SvnDataSource
from app.utils import CommandExecutionError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

CI_TXT_FILENAME: Final[str] = "committee-info.txt"
CI_YAML_FILENAME: Final[str] = "committee-info.yaml"


class CommitteeInfoOutOfDateError(CommandExecutionError):
    """svn refused a commit of committee-info as out of date: somebody committed to it after the revision
    the write read it at (`CommitteeInfoCopy.for_update`), and nothing of the write was committed. Still a
    `CommandExecutionError`, so a caller that answers every svn failure alike goes on doing so."""


class Owner(Protocol):
    """Where the two files are, asked at each use rather than once: BAT's `DataBundle` is one."""

    @property
    def ci_txt_path(self) -> pathlib.Path: ...

    @property
    def ci_yaml_path(self) -> pathlib.Path: ...

    def get_data_source(self, ds_type: DataSourceType) -> SvnDataSource: ...

    async def load_ci(self) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
        """committee-info as the working copy has it, which `for_update` reads at head: `CommitteeInfoCopy.load`,
        asked through the owner so that what intercepts the owner's reading intercepts this one too."""
        ...

    async def update_data_source(self, ds_type: DataSourceType, *path_segments: str) -> None: ...


class CommitteeInfoCopy:
    def __init__(self, owner: Owner) -> None:
        self._owner = owner
        # Held across a read of committee-info and the commit that writes it back, so two of them
        # cannot interleave - see `for_update`.
        self._write_lock = asyncio.Lock()
        # the revision each file was parsed at, while a write is in progress
        self._parsed_revisions: dict[DataSourceType, str] = {}

    async def load(self) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
        """committee-info as the working copy has it, which is not always as the repository does.

        Read-only callers want this. Anything that will write the file back has to take `for_update`
        instead, or it writes a whole file computed from a copy that may be several revisions old.
        """
        ci_parser = CommitteeInfoParser(self._owner.ci_txt_path)
        return await ci_parser.parse_txt(), await ci_parser.parse_yaml()

    @contextlib.asynccontextmanager
    async def for_update(self) -> AsyncIterator[tuple[CommitteeInfo, CommitteeInfoYaml]]:
        """committee-info as the repository has it, for a read that will be written back.

        Both writes are whole-file: the parsed object is serialised and put over what is there,
        so a read that is behind does not merge badly, it reverts. And the owner's `load_ci` parses the
        working copy, which nothing refreshes but a pubsub notification arriving - so two applies
        inside that window both read the file as it stood before either of them, and the second
        one silently undid the first. That is what happened to committee-info.txt after the first
        meeting with actions without a meeting: updated, committed, read again from the old copy,
        and committed back (#906).

        So: the copy is brought up to date, and the lock is held until the caller is done writing,
        which makes a second apply wait and then read what the first one committed.

        The revision each file was parsed at is pinned for the same length of time, because the
        lock holds off other applies and nothing else: a person committing the file by hand mid-
        apply is picked up by the pubsub listener, which moves the recorded revision, and the
        commit would then be made against a revision this never read - accepted by svnmucc, and
        reverting them exactly as one apply used to revert another. Pinned, subversion refuses it
        and the apply fails instead of quietly winning.
        """
        async with self._write_lock:
            await self._owner.update_data_source(DataSourceType.CI_TXT)
            await self._owner.update_data_source(DataSourceType.CI_YAML)
            self._parsed_revisions = {}
            for ds_type in (DataSourceType.CI_TXT, DataSourceType.CI_YAML):
                # An instance with no working copy for these has no revision to pin and no commit
                # to make either; the checklist and the end-to-end harness both run that way.
                with contextlib.suppress(ValueError):
                    self._parsed_revisions[ds_type] = self._owner.get_data_source(ds_type).svn_info.revision
            try:
                yield await self._owner.load_ci()
            finally:
                self._parsed_revisions = {}

    def unread(self, ci_text: CommitteeInfo, ci_yaml: CommitteeInfoYaml) -> dict[str, list[str]]:
        """By file name, the lines of the working copy that `ci_text` and `ci_yaml`, its parse, leave out
        (`unread_in_txt`, `unread_in_yaml`): what a commit of the parse written back would take out. Read as
        the parser reads them, so a byte that is not UTF-8 is a line like any other."""

        def text(path: pathlib.Path) -> str:
            return path.read_text(encoding="utf-8", errors="surrogateescape") if path.exists() else ""

        unread = {
            CI_TXT_FILENAME: unread_in_txt(text(self._owner.ci_txt_path), ci_text),
            CI_YAML_FILENAME: unread_in_yaml(text(self._owner.ci_yaml_path), ci_yaml),
        }
        return {name: lines for name, lines in unread.items() if lines}

    async def commit_files(self, contents: dict[DataSourceType, str], asf_id: str, commit_message: str) -> None:
        """Commit committee-info files as the texts given, in one revision.

        Texts rather than models, for the roster service, which renders the files itself and keeps the
        yaml in the file's order - `CommitteeInfoYamlSerializer` sorts it. One revision, because the txt
        landing without the yaml leaves a body the yaml never gets: the next write reads the txt back.
        Raises `CommitteeInfoOutOfDateError` where a file was committed to since the revision it was read at.
        """
        sources = {ds_type: self._owner.get_data_source(ds_type) for ds_type in contents}
        _LOGGER.info("committing new versions of %s", ", ".join(source.path.name for source in sources.values()))
        # pinned where a write is in progress, so a commit landing under us is refused rather than
        # overwritten (`for_update`); svnmucc takes one baseline, and the older refuses both
        revisions = [self._parsed_revisions.get(t, s.svn_info.revision) for t, s in sources.items()]

        async with aiofiles.tempfile.TemporaryDirectory() as directory:
            puts: list[tuple[pathlib.Path, str]] = []
            for ds_type, content in contents.items():
                path = pathlib.Path(directory) / sources[ds_type].path.name
                async with aiofiles.open(path, "w", encoding="utf-8") as f:
                    await f.write(content)
                puts.append((path, sources[ds_type].svn_info.url))
            try:
                await svn.put_many(puts, asf_id, commit_message, svn.CommitOptions(revision=min(revisions, key=int)))
            except CommandExecutionError as ex:
                if svn.is_out_of_date(ex):
                    raise CommitteeInfoOutOfDateError(ex.returncode, ex.output) from ex
                raise

        # committed from temporary files: the working copy holds the old text until it is updated (#906)
        for source in sources.values():
            await source.update()
