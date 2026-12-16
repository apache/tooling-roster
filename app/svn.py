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

import dataclasses
import datetime
import logging
import re
from functools import cached_property
from typing import TYPE_CHECKING, Final, Self

import pydantic
import pydantic_xml

from app import config, utils

if TYPE_CHECKING:
    import pathlib

_LOGGER = logging.getLogger(__name__)


class SvnInfo(pydantic.BaseModel):
    """A dataclass to hold information about a file in a subversion repository."""

    path: str
    name: str | None = None
    url: str
    relative_url: str
    repository_root: str
    revision: str
    last_changed_author: str
    last_changed_rev: str
    last_changed_date: str
    checksum: str | None = None
    text_last_updated: str | None = None

    @property
    def revision_number(self) -> int:
        return int(self.revision)

    @property
    def relative_path(self) -> str:
        return self.relative_url.removeprefix("^/")

    @property
    def last_changed_rev_number(self) -> int:
        return int(self.last_changed_rev)

    @cached_property
    def last_changed_datetime_utc(self) -> datetime.datetime:
        date_str = self.last_changed_date.split("(")[0].strip()
        return datetime.datetime.strptime(date_str, "%Y-%m-%d %H:%M:%S %z").astimezone(datetime.UTC)

    @classmethod
    async def from_url(cls, url: str) -> Self:
        output = await _run_svn_info(url)

        nfo = {}
        for line in output.split("\n"):
            k, v = line.split(":", 1)
            nfo[k.replace(" ", "_").lower()] = v.strip()

        return cls.model_validate(nfo)

    @classmethod
    async def from_path(cls, path: pathlib.Path) -> Self:
        return await cls.from_url(str(path))


class SvnLogEntry(pydantic_xml.BaseXmlModel):
    revision: int = pydantic_xml.attr()
    author: str = pydantic_xml.element()
    date: str = pydantic_xml.element()
    msg: str | None = pydantic_xml.element(default=None)

    @property
    def datetime(self) -> datetime.datetime:
        return datetime.datetime.fromisoformat(self.date)


class SvnLog(pydantic_xml.BaseXmlModel, tag="log"):
    entries: list[SvnLogEntry] = pydantic_xml.element(tag="logentry")


_OUT_OF_DATE: Final[tuple[str, ...]] = ("E160024", "E160028", "E170004")
"""The codes svn answers an out-of-date commit with: a conflict in the transaction, a file out of date -
which a local repository says - and an item out of date, which a repository over http may say instead."""


def is_out_of_date(ex: utils.CommandExecutionError) -> bool:
    """Whether svn refused a commit because a path it writes was committed to after the base revision
    the commit was made against (`CommitOptions.revision`): somebody else committed first, and nothing
    of this commit was made."""
    return any(code in ex.output for code in _OUT_OF_DATE)


async def _run_svnmucc_command(*args: str, password: str | None = None) -> str:
    return await utils.run_command("svnmucc", *args, stdin=password)


async def _run_svn_command(sub_cmd: str, path: list[str], *args: str, password: str | None = None) -> str:
    return await utils.run_command("svn", *[sub_cmd, *args, *path], stdin=password)


async def _run_svn_info(path_or_url: str) -> str:
    _LOGGER.debug("fetching svn info for '%s'", path_or_url)
    return await _run_svn_command("info", [path_or_url])


async def update(path: pathlib.Path) -> str:
    _LOGGER.debug("running svn update for '%s'", path)
    return await _run_svn_command("update", [str(path)], "--parents")


async def cleanup(path: pathlib.Path) -> str:
    """Release the locks an interrupted operation leaves on a working copy.

    Subversion refuses every later write to such a copy until this has been run, so a data source
    interrupted once stays behind the repository for good - which is one way the tool came to be
    reading a committee-info.txt several revisions old (#906).
    """
    _LOGGER.debug("running svn cleanup for '%s'", path)
    return await _run_svn_command("cleanup", [str(path)])


async def get_log(path: pathlib.Path, max_log_entries: int | None = None, revisions: str | None = None) -> SvnLog:
    _LOGGER.debug("running svn log for '%s'", path)

    args = ["--xml"]

    if revisions is not None:
        args.extend(["--revision", revisions])

    if max_log_entries is not None:
        args.extend(["--limit", str(max_log_entries)])

    log_output = await _run_svn_command("log", [str(path)], *args)
    return SvnLog.from_xml(log_output)


async def get_revision_property(path: pathlib.Path, revision: int, name: str) -> str | None:
    """One revision property of ``revision``, or None where it carries none of that name.

    A network call, like ``get_content``: revision properties live on the repository rather
    than in the working copy. None rather than a raise for an absent property, because every
    caller is asking whether a revision was annotated at all - ``svn propget`` exits non-zero
    for an unset property exactly as it does for an unreachable server, and neither answer is
    "this revision says so".
    """
    _LOGGER.debug("running svn propget --revprop for '%s': r%s %s", path, revision, name)
    try:
        value = await _run_svn_command("propget", [name, str(path)], "--revprop", "-r", str(revision))
    except Exception:
        _LOGGER.debug("no revision property '%s' on r%s of '%s'", name, revision, path, exc_info=True)
        return None

    return value.strip() or None


async def get_content(path: pathlib.Path, revision: int) -> str:
    """The contents this file had at ``revision``.

    A working copy holds only the revision it is at, so this reaches the repository for
    anything older - it is a network call, not a local read.
    """
    _LOGGER.debug("running svn cat for '%s': r%s", path, revision)
    return await _run_svn_command("cat", [str(path)], "-r", str(revision))


async def get_diff(path: pathlib.Path, revision: int) -> str:
    _LOGGER.debug("running svn diff for '%s': r%s", path, revision)
    return await _run_svn_command(
        "diff",
        [str(path)],
        "-c",
        str(revision),
    )


def _fill_args(
    args: list[str], username: str, message: str, revision: str | None = None, proxy_commit: bool = False
) -> str | None:
    """Populate the common svn/svnmucc arguments.

    Returns the password to feed via stdin (using ``--password-from-stdin``), or
    None if no password is required. The password is never placed on the command
    line, as that would expose it to other users on the host and to log files.
    """
    args.extend(["--non-interactive", "--with-revprop", "asf:tool=bat"])
    # A commit of one file needs no help; one of hundreds - publishing the minutes pages is the
    # one that does - sends each as its own request inside the transaction, so more than the
    # client's built-in four lets them overlap on the wire rather than queue behind each other.
    args.extend(["--config-option", f"servers:global:http-max-connections={config.get().svn.http_max_connections}"])

    password = None
    if proxy_commit:
        # a proxy commit for nobody is BAT's own: it names nobody, and says nothing it did not do
        if username:
            args.extend(["--with-revprop", f"asf:uid={username}"])
            message = f"{message}\ncommitted by the BAT on behalf of {username}"
        args.extend(["-m", message])
    else:
        args.extend(["--username", username, "--password-from-stdin"])
        args.extend(["-m", message])
        password = config.get().svn.passwd

    if revision is not None:
        args.extend(["-r", revision])

    return password


@dataclasses.dataclass(frozen=True)
class CommitOptions:
    """How a commit is made, as against what it puts there.

    Who commits, saying what, and which files - those are the commit. These four are the
    circumstances: the revision it is made against, whether it goes through the proxy, and
    the directories to create or urls to delete in the same revision. Grouping them keeps
    the common call short: most callers want none of this and say
    `commit(path, url, uid, message)`.

    `mkdir` and `remove` are meaningful only to `put_many`; `commit` puts one file and has
    nothing to make room for.
    """

    revision: str | None = None
    proxy_commit: bool = False
    mkdir: list[str] | None = None
    remove: list[str] | None = None


def committed_revision(output: str) -> int | None:
    """The revision a commit made, from what svnmucc says of it ("r123 committed by ..."), or None where it
    says no such thing."""
    found = re.search(r"\br(\d+) committed\b", output)
    return int(found.group(1)) if found is not None else None


async def commit(
    path: pathlib.Path, url: str, username: str, message: str, options: CommitOptions | None = None
) -> str:
    """One file, as one commit. `put_many` with the list spelled out."""
    _LOGGER.debug("running svnmucc put for user '%s' to '%s'", username, url)
    return await put_many([(path, url)], username, message, options)


async def put_many(
    files: list[tuple[pathlib.Path, str]],
    username: str,
    message: str,
    options: CommitOptions | None = None,
) -> str:
    """Several files in one revision, each from a local path to a url.

    svnmucc takes a list of operations and applies them as a single commit, which is what makes
    this worth having over a loop of `commit`: publishing a page is not a change on its own -
    the meeting page, the committee pages it touched and the indexes that link them are one
    change to one record, and half of it landing is a site that contradicts itself. A page that
    stopped being written belongs to that same change, not a separate one: `remove` names urls
    to delete in the same commit as whatever else is added or overwritten.

    `mkdir` names directories to create first, in the same revision, for the same reason the
    year directory is created before a minutes file is put into it: svnmucc will not create a
    parent on the way.
    """
    options = options or CommitOptions()
    _LOGGER.debug(
        "running svnmucc put for user '%s' for %s files, %s removed", username, len(files), len(options.remove or [])
    )

    args: list[str] = []
    for directory in options.mkdir or []:
        args.extend(["mkdir", directory])
    for url in options.remove or []:
        args.extend(["rm", url])
    for path, url in files:
        args.extend(["put", str(path), url])

    password = _fill_args(args, username, message, options.revision, options.proxy_commit)
    return await _run_svnmucc_command(*args, password=password)


async def mkdir(url: str, username: str, message: str, revision: str | None = None, proxy_commit: bool = False) -> str:
    _LOGGER.debug("running svnmucc mkdir for user '%s' to '%s'", username, url)

    args = [
        "mkdir",
        url,
    ]

    password = _fill_args(args, username, message, revision, proxy_commit)
    return await _run_svnmucc_command(*args, password=password)


async def delete(url: str, username: str, message: str, revision: str | None = None, proxy_commit: bool = False) -> str:
    _LOGGER.debug("running svnmucc rm for url '%s' by user '%s'", url, username)

    args = [
        "rm",
        url,
    ]

    password = _fill_args(args, username, message, revision, proxy_commit)
    return await _run_svnmucc_command(*args, password=password)


async def move(src_url: str, target_url: str, username: str, message: str, revision: str | None = None) -> str:
    _LOGGER.debug("running svnmucc mv for user '%s' moving '%s' to '%s'", username, src_url, target_url)

    args = [
        "mv",
        src_url,
        target_url,
    ]

    password = _fill_args(args, username, message, revision)
    return await _run_svnmucc_command(*args, password=password)


async def add(path: pathlib.Path) -> None:
    _LOGGER.debug("running svn add for path '%s'", path)

    await _run_svn_command("add", [str(path)])


async def move_inplace(src: pathlib.Path, target: pathlib.Path) -> None:
    _LOGGER.debug("running svn move for '%s' -> '%s'", src, target)

    await _run_svn_command("move", [str(src), str(target)])


async def commit_inplace(paths: list[pathlib.Path], username: str, message: str, revision: str | None = None) -> str:
    _LOGGER.debug("running svn commit for paths '%s' by user '%s'", paths, username)

    args = []

    password = _fill_args(args, username, message, revision)
    return await _run_svn_command("commit", [str(p) for p in paths], *args, password=password)


async def checkout(url: str, path: str, depth: str | None = None) -> str:
    _LOGGER.debug("running svn checkout for url '%s'", url)

    args = []

    if depth is not None:
        args.extend(["--depth", depth])

    return await _run_svn_command("checkout", [url, path], *args)
