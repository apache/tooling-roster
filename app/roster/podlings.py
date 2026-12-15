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

"""The Incubator's podlings, as the roster gives them to the rest of BAT.

podlings.xml is the Incubator's file, so the roster reads it and does not keep it: a podling is not
a body the board created, it is not in the record, and nothing the roster writes mentions one. What
the roster adds is that it is the one place the file is read - every other reader asks here, and gets
the same entries (`Podling`) or the same document (`document`). See docs/roster-service.md.
"""

from __future__ import annotations

import collections
import dataclasses
import logging
from typing import TYPE_CHECKING, Final
from xml.etree import ElementTree

import aiofiles
import aiohttp

from app import slugs
from app.roster import working_copy

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterable

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

PODLINGS_XML_URL: Final[str] = "https://incubator.apache.org/podlings.xml"


@dataclasses.dataclass
class Podling:
    id: str
    """The podling's resource id, which is also its LDAP project group name."""
    name: str
    description: str
    status: str
    ended: str | None = None
    """The day it stopped incubating, as podlings.xml writes it - `enddate`. Absent for one still
    incubating, and for the handful the Incubator has never dated."""
    aliases: tuple[str, ...] = ()
    """Ids the Incubator has filed this podling under before - `resourceAliases`. A podling that
    renamed keeps one entry, under the id it ended with or the one it started with, and the record
    heads its earlier reports with the name it had then."""
    resolution: str | None = None
    """What it became, as `<resolution link=...>` names it: "Oltu" for Amber, but also "DB Derby"
    for a podling that became part of a project, and "OpenZipkin" for one that left the Foundation."""


class PodlingsParser:
    """Parses the Incubator's podlings.xml into the currently incubating podlings.

    See https://svn.apache.org/repos/asf/incubator/public/trunk/content/podlings.xml"""

    @classmethod
    async def parse(cls, path: pathlib.Path, incubating_only: bool = True) -> list[Podling]:
        async with aiofiles.open(path, encoding="utf-8") as fp:
            data = await fp.read()

        return cls._parse(data, incubating_only)

    @classmethod
    async def parse_url(cls, url: str, incubating_only: bool = True) -> list[Podling]:
        async with aiohttp.ClientSession() as session, session.get(url) as response:
            response.raise_for_status()
            data = await response.text()

        return cls._parse(data, incubating_only)

    @classmethod
    def _parse(cls, data: str, incubating_only: bool = True) -> list[Podling]:
        # podlings.xml is the Incubator's own file, fetched from ASF subversion over https and
        # written by ASF committers - not a document a stranger hands this app. `ElementTree`
        # resolves no external entities, so what is left of S314 here is a decompression bomb
        # committed to the Incubator's repository, which would be a different problem entirely.
        # A parse of XML from anywhere else should carry this argument or use `defusedxml`.
        root = ElementTree.fromstring(data)  # noqa: S314

        podlings = []
        for element in root.findall("podling"):
            # only projects still in incubation can graduate, which is what the caller asking for
            # the graduation picker wants. The board minutes site asks for all of them, because
            # what it needs to know about a podling is which of the three it is.
            status = element.get("status") or "current"
            if incubating_only and status != "current":
                continue

            name = element.get("name")
            resource = element.get("resource")
            if name is None or resource is None:
                continue

            description_element = element.find("description")
            description = description_element.text if description_element is not None else None
            resolution = element.find("resolution")

            podlings.append(
                Podling(
                    id=resource,
                    name=name,
                    # collapse the whitespace the XML wraps the description in
                    description=" ".join(description.split()) if description else "",
                    status=status,
                    ended=element.get("enddate"),
                    # "lucene-net, lucene-dot-net": the file puts a space after the comma
                    aliases=tuple(
                        alias.strip() for alias in (element.get("resourceAliases") or "").split(",") if alias.strip()
                    ),
                    resolution=resolution.get("link") if resolution is not None else None,
                )
            )

        return podlings


async def from_file(path: pathlib.Path) -> list[Podling]:
    """Every podling the file has ever held - incubating, graduated and retired alike."""
    return await PodlingsParser.parse(path, incubating_only=False)


async def from_url(url: str = PODLINGS_XML_URL) -> list[Podling]:
    """Every podling the Incubator's published copy holds, for an instance with no working copy."""
    return await PodlingsParser.parse_url(url, incubating_only=False)


async def register(update: bool = True) -> list[Podling] | None:
    """Every podling in the roster's working copy of the register (`working_copy`) - brought up to date first,
    unless `update` is False - or None where it cannot be read. A caller that reads the record with it folds it
    (`names.fold_register`) before reading, so the record is read by the names of the copy it brought.

    The `svn update` failing is only a warning: the working copy is a month stale at worst, and that is
    what `SvnDataSource.update` already does. A file that cannot be read at all is the caller's to
    decide about, which is why this is None and not an empty list: "no register" and "a register with no
    podlings" mean different things to every reader of it.
    """
    try:
        return await read(update=update)
    except UnreadableError:
        return None


class UnreadableError(Exception):
    """The register cannot be read, and why, as its reader said it: a parse error names the line and
    column."""


async def read(*, update: bool = True) -> list[Podling]:
    """`register`, raising `UnreadableError` where it would answer None."""
    files = working_copy.get()
    if update:
        await files.update_podlings()
    path = files.podlings_path
    try:
        return await from_file(path)
    except (OSError, UnicodeDecodeError, ElementTree.ParseError) as error:
        _LOGGER.error("roster: cannot read the podlings from '%s': %s", path, error)
        raise UnreadableError(str(error)) from error


async def served(*, fetch: bool = True) -> list[Podling]:
    """What `GET /api/roster/podlings` answers: the register as the roster's working copy has it (`read`, not
    brought up to date). Raises `UnreadableError` where it cannot be read.

    Where the working copy has no podlings.xml at all - an instance run without the Incubator's data - the
    Incubator's published copy instead, so that the graduation picker still has podlings to offer (#471).
    Only this answer fetches it - and so whatever reads it, through `roster_client.podlings`: BAT's podlings,
    and the directory's daily drift check (`app.directory.drift`). Not with `fetch` False (`?fetch=false`),
    which is how every reader of the record asks, rather than ask incubator.apache.org on a timer: the
    working copy, or `UnreadableError`."""
    path = working_copy.get().podlings_path
    if path.exists() or not fetch:
        return await read(update=False)
    _LOGGER.info("no podlings file at '%s', fetching from '%s'", path, PODLINGS_XML_URL)
    try:
        return await from_url()
    except Exception as error:
        _LOGGER.exception("failed to fetch podlings from '%s'", PODLINGS_XML_URL)
        raise UnreadableError(f"the published copy could not be fetched: {error}") from error


def incubating(podlings: Iterable[Podling]) -> list[Podling]:
    """The podlings still incubating, which are the only ones that can graduate."""
    return [podling for podling in podlings if podling.status == "current"]


def ids(podlings: Iterable[Podling]) -> frozenset[str]:
    """Every id the Incubator has filed a podling under - its resource id and its earlier ones."""
    return frozenset(i for podling in podlings for i in (podling.id, *podling.aliases))


def now_called(podling: Podling) -> str:
    """The name a podling goes by now: what `<resolution link>` says it became, where that is one of
    the podling's own ids - "Oltu" for Amber, filed as `amber` with `oltu` beside it - and its own name
    otherwise. A link naming something else is where it went, not what it was called: "DB Derby" is a
    part of a project, and "OpenZipkin" a project outside the Foundation."""
    own = {_id_of(name) for name in (podling.name, podling.id, *podling.aliases)}
    if podling.resolution and _id_of(podling.resolution) in own:
        return podling.resolution
    return podling.name


def renames(podlings: Iterable[Podling]) -> list[tuple[Podling, str, tuple[str, ...]]]:
    """`(the podling, the name it goes by now, every other name and id it was filed under)` for each
    podling that renamed.

    A podling renamed where the register says so: `resourceAliases`, or a `<resolution link>` naming
    one of its own ids. Every other podling is one name and one id, and the two are left to say what
    they say.

    An alias that is another podling's own id is not one of this podling's names. Agila lists `ode`,
    and links "ODE" - "Project activity transferred to another Incubator project" - and ODE is a
    podling of its own: where Agila's work went, not what Agila was called.
    """
    podlings = list(podlings)
    ids = collections.Counter(podling.id for podling in podlings)
    found = []
    for listed in podlings:
        podling = dataclasses.replace(
            listed, aliases=tuple(alias for alias in listed.aliases if alias == listed.id or not ids[alias])
        )
        now = now_called(podling)
        if not podling.aliases and now == podling.name:
            continue
        former = tuple(name for name in (podling.name, podling.id, *podling.aliases) if _id_of(name) != _id_of(now))
        if former:
            found.append((listed, now, former))
    return found


def renamed(podlings: Iterable[Podling]) -> list[tuple[str, str]]:
    """`(the name then, the name now)` for every name and id a podling that renamed was filed under
    (`renames`)."""
    return [(name, now) for _, now, former in renames(podlings) for name in former]


def _id_of(name: str) -> str:
    """A name as an id, so "Lucene.NET" and `lucene.net` are one: what `slugs.slugify` makes of it."""
    return slugs.slugify(name, "")


def document(podling: Podling, renamed: tuple[str, tuple[str, ...]] | None = None) -> dict[str, object]:
    """The wire form: absent means absent, as a record document's is. `renamed` is `(the name it goes by now,
    every other name and id it was filed under)`, for a podling that renamed (`renames`)."""
    found: dict[str, object] = {"id": podling.id, "name": podling.name, "status": podling.status}
    if podling.ended:
        found["ended"] = podling.ended
    if podling.aliases:
        found["former"] = list(podling.aliases)
    if podling.description:
        found["description"] = podling.description
    if renamed is not None:
        found["renamed"] = {"name": renamed[0], "former": list(renamed[1])}
    return found


def documents(podlings: list[Podling]) -> list[dict[str, object]]:
    """The register in its wire form, as `GET /api/roster/podlings` answers it: each podling's `document`,
    with `renamed` on each that renamed - read over the whole register, as `renames` reads it. What a reader
    folds into name lookup comes with the podlings, so the fold needs nothing else of the roster."""
    renamed = {id(podling): (now, former) for podling, now, former in renames(podlings)}
    return [document(podling, renamed.get(id(podling))) for podling in podlings]
