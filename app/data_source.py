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

from __future__ import annotations

import abc
import asyncio
import enum
import logging
from enum import Enum
from typing import TYPE_CHECKING

from app import optional, svn
from app.svn import SvnInfo
from app.utils import CommandExecutionError

if TYPE_CHECKING:
    import pathlib

_LOGGER = logging.getLogger(__name__)


class DataSourceType(Enum):
    BOARD_DIR = enum.auto()
    BOARD_PAGES = enum.auto()
    CALENDAR_MD = enum.auto()
    CALENDAR_TXT = enum.auto()
    CI_TXT = enum.auto()
    CI_YAML = enum.auto()
    COMMITTERS = enum.auto()
    FOUNDATION = enum.auto()
    ICLAS_TXT = enum.auto()
    MEMBERS_TXT = enum.auto()
    PUBLISHED_MINUTES = enum.auto()
    PODLINGS_XML = enum.auto()


class DataSource(abc.ABC):
    @abc.abstractmethod
    async def update(self, *path_segments: str) -> None: ...


class SvnDataSource(DataSource):
    def __init__(self, name: str, path: pathlib.Path, parent: SvnDataSource | None = None) -> None:
        self._name = name
        self._path = path
        self._parent = parent
        self._lock: asyncio.Lock = asyncio.Lock()
        self._svn_info: SvnInfo | None = None

    @property
    def name(self) -> str:
        return self._name

    @property
    def path(self) -> pathlib.Path:
        return self._path

    @property
    def filename(self) -> str:
        return self._path.name

    async def lock(self) -> None:
        """Acquire this data source's lock, and its parent's ahead of it.

        All or nothing: the caller pairs a successful ``lock()`` with one ``release()``,
        so a failure partway up the chain has to leave nothing held. Waiting on the lock
        below is the one place this suspends, and a task cancelled there would otherwise
        keep the parent - shared by every sibling data source - locked for good.
        """
        if self._parent is not None:
            await self._parent.lock()

        try:
            await self._lock.acquire()
        except BaseException:
            if self._parent is not None:
                self._parent.release()
            raise

        _LOGGER.debug("acquired lock for DS '%s'", self.name)

    def release(self) -> None:
        self._lock.release()
        _LOGGER.debug("released lock for DS '%s'", self.name)

        if self._parent is not None:
            self._parent.release()

    @property
    def is_present(self) -> bool:
        return self._path.exists()

    @property
    def svn_info(self) -> SvnInfo:
        return optional.unwrap(self._svn_info)

    @property
    def svn_info_read(self) -> SvnInfo | None:
        """The svn info, or None where it has not been read: for the status page, which lists every
        source whether or not an update reached it, and for a revision sync that skips one it did not."""
        return self._svn_info

    async def update(self, *path_segments: str) -> None:
        await self.lock()
        try:
            _LOGGER.debug("update DS '%s'", self.name)
            try:
                await svn.update(self.path.joinpath(*path_segments))
            except CommandExecutionError as e:
                # A working copy left locked by an interrupted operation refuses every update
                # after it, so warning and carrying on meant reading a file that had silently
                # stopped moving. Cleanup releases those locks and the update is worth one more
                # attempt after it; if that fails too the warning stands, as it did before (#906).
                _LOGGER.warning("failed to update svn data source '%s': %s", self.name, e)
                try:
                    # The working copy is what holds the locks, and half of these data sources are
                    # a single file inside one - committee-info.txt among them, which is the file
                    # this exists for. `svn cleanup` answers E155007 for a file and cleans
                    # nothing, so the retry ran against the same locks and the warning below
                    # claimed a cleanup that had not happened.
                    await svn.cleanup(self.path if self.path.is_dir() else self.path.parent)
                    await svn.update(self.path.joinpath(*path_segments))
                    _LOGGER.info("data source '%s' updated after a cleanup", self.name)
                except CommandExecutionError as still_failing:
                    _LOGGER.warning("data source '%s' is behind after a cleanup: %s", self.name, still_failing)

            try:
                self._svn_info = await SvnInfo.from_path(self.path)
            except CommandExecutionError as e:
                _LOGGER.warning("failed to retrieve svn info for data source '%s': %s", self.name, e)
        finally:
            self.release()

    @classmethod
    def from_path(cls, name: str, path: pathlib.Path, parent: SvnDataSource | None = None) -> SvnDataSource:
        return SvnDataSource(name, path, parent)


class OptionalSvnDataSource(SvnDataSource):
    """A file the working copy may not hold: iclas.txt, where the checkout leaves `foundation/officers/` out.
    Asked for at each update, which brings it in where the checkout is sparse and svn lets it; where it
    stays absent, that is said once, as information, rather than warned of at every load and catch-up."""

    _absence_told: bool = False

    async def update(self, *path_segments: str) -> None:
        if not self.is_present:
            await self.lock()
            try:
                await svn.update(self.path)
            except CommandExecutionError:
                pass  # absent, which is said below, once
            finally:
                self.release()
        if self.is_present:
            await super().update(*path_segments)
        elif not self._absence_told:
            self._absence_told = True
            _LOGGER.info("'%s' is not in the working copy: nothing is matched against it until it is", self.name)
