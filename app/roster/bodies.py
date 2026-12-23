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

"""Which committees and offices exist today, as the roster gives that to the rest of BAT.

Of record, the answer is the record's: what it would render into section 1 of committee-info.txt.
Until then it is section 1 as the working copy has it, read through the roster's own reader - so a
caller gets the same answer either side of the flip, and reads neither file itself. See
docs/roster.md.
"""

from __future__ import annotations

import dataclasses
import logging
from typing import TYPE_CHECKING, Any, Final

import pydantic
import yaml
from asfauthz.quart.service_http import UnavailableError

from app import config, read_only, slugs
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import committee_info, names, record, rendering, store, working_copy

if TYPE_CHECKING:
    import pathlib

    from app.committee_info_file.sections import Reporting
    from app.roster.layout import Layout, Person
    from app.roster.names import Renamed
    from app.roster.record import Body

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

READING_ERRORS: Final = (OSError, yaml.YAMLError, pydantic.ValidationError, committee_info.ReadingError)
"""What reading committee-info into a record raises where the files are not what the reader accepts."""


async def listed() -> list[tuple[Body, str]]:
    """The bodies section 1 lists today, and the name each is listed under.

    Raises `committee_info.ReadingError` where section 1 cannot be read into bodies - two rows that
    are one body, which the roster refuses to seed from too.
    """
    if config.get().roster.of_record:
        roster = await store.load()
        if roster.seeded:
            return listed_by(roster)
        _LOGGER.warning("roster: of record, but never seeded - reading which bodies exist from the files")
    return await listed_in(working_copy.get().path(working_copy.File.CI_TXT))


async def listed_by_record_id() -> list[tuple[Body, str]]:
    """What `listed` answers, each body under the id the roster's record keeps it by - committee-info.yaml's
    own for a PMC whose name does not slugify to it (the slug `climate` against the yaml's
    `openclimateworkbench`). Of record and seeded, the record's; until then section 1 with the yaml's ids,
    and nothing else in either file, so that a directors row without a uid takes nothing down. A yaml that
    names no committee raises `ReadingError` rather than hand out slugs as ids; one cut short partway
    through cannot be told from a whole one, and gives slugs for what it lost."""
    if config.get().roster.of_record:
        roster = await store.load()
        if roster.seeded:
            return listed_by(roster)
    ci_txt, ci_yaml = await working_copy.get().load_ci()
    if not any(entries for entries in ci_yaml.data.values() if isinstance(entries, dict)):
        raise committee_info.ReadingError("committee-info.yaml names no committee")
    return committee_info.section_1(ci_txt, ci_yaml)


async def listed_documents(*, record_ids: bool = False) -> list[dict[str, Any]]:
    """What `client.listed` answers, and `GET /api/roster/listed` writes: each body section 1 lists today as its
    document, with the name it is listed under beside it (`listed_as`), in section 1's order; under the id the
    record keeps it by where `record_ids` (`listed_by_record_id`), and under the slug of its name where not
    (`listed`). `UnavailableError` where section 1 cannot be read into bodies - and, with `record_ids`, where
    the files cannot be read at all."""
    errors = READING_ERRORS if record_ids else committee_info.ReadingError
    try:
        found = await (listed_by_record_id() if record_ids else listed())
    except errors as error:
        raise UnavailableError(str(error)) from error
    return [{**body.document(), "listed_as": name} for body, name in found]


async def listed_in(ci_txt: pathlib.Path) -> list[tuple[Body, str]]:
    """What a committee-info.txt lists - BAT's working copy, or a script's copy of the file."""
    return committee_info.section_1(await CommitteeInfoParser(ci_txt).parse_txt())


async def holders_in(ci_txt: pathlib.Path) -> dict[str, str]:
    """`{id: who chairs or holds it, as written}` for every body a copy of committee-info.txt lists -
    one snapshot of the file's history, for the checks that hold the minutes against it."""
    return committee_info.holders(await CommitteeInfoParser(ci_txt).parse_txt())


def listed_by(roster: store.Roster) -> list[tuple[Body, str]]:
    """What the record would render into section 1. Raises `ValueError` for a roster never seeded,
    which has no section 1 to render: answering an empty list would say that nothing exists."""
    if roster.layout is None:
        raise ValueError("the roster has never been seeded, so it cannot say which bodies exist")
    return rendering.listed(roster.bodies, roster.layout)


async def renamed() -> list[Renamed]:
    """The bodies that renamed, and every name each went by before, by id.

    Of record and seeded, the record's. Until then the files', read the way the record is seeded from
    them - so a body's name now is the one section 1 lists either side of the flip, not the yaml's
    `:name:`, which is not always the same ("Security" for "Security Team"). Read that way, whatever
    stops a seed stops this: `committee_info.ReadingError` for a director's row written without a uid,
    as well as whatever reading the files raises. `listed` reads section 1 alone, and answers then.
    """
    if config.get().roster.of_record:
        roster = await store.load()
        if roster.seeded:
            return sorted(names.of_record(roster.bodies.values()), key=lambda body: body.id)
        _LOGGER.warning("roster: of record, but never seeded - reading what was renamed from the files")
    ci_txt, ci_yaml = await working_copy.get().load_ci()
    found, _layout = committee_info.read(ci_txt, ci_yaml)
    return sorted(names.of_record(found.values()), key=lambda body: body.id)


@dataclasses.dataclass(frozen=True)
class Current:
    """Every body section 1 lists today, with its people by uid - what the rest of BAT loads its
    committees and offices from, rather than reading committee-info itself.

    Besides the bodies, three things the files carry and the record does not, each for as long as the
    files carry it: the name and address each uid is written with, for a person the directory does not
    know; the yaml's `:name`, the title a committee's chair holds as an officer ("Security" for the
    Security Team); and section 2, the reporting schedule, while the file keeps it.
    """

    listed: list[tuple[Body, str]]
    """Each body, and the name section 1 lists it under, in section 1's order."""
    titles: dict[str, str]
    """The yaml's `:name` by id, for each body the yaml has an entry for."""
    written: dict[str, Person]
    """The name and address the files write each uid with, first occurrence first."""
    periods: dict[str, list[str]]
    """Section 2's reporting periods, by the months heading them, each a list of names."""
    next_month: list[Reporting]
    renamed: list[Renamed]
    """Every body that renamed, under the name the yaml writes now - which is what name lookup folds to."""
    in_yaml: list[str] = dataclasses.field(default_factory=list)
    """The ids committee-info.yaml has an entry for, which report monthly where section 2 does not say."""
    without_account: dict[str, Person] = dataclasses.field(default_factory=dict)
    """By id, the chair or holder section 1 writes with no account - an address that is not one of ours."""

    def document(self) -> dict[str, Any]:
        return {
            "bodies": [
                {**body.document(), "listed_as": name, **_lists(body, name), **self._beside(body)}
                for body, name in self.listed
            ],
            "written": {uid: {"name": person.name, "email": person.email} for uid, person in self.written.items()},
            "reporting": {
                "periods": self.periods,
                "next_month": [entry.model_dump(exclude_none=True) for entry in self.next_month],
                "yaml": sorted(set(self.in_yaml)),
            },
            "renamed": [renamed.document() for renamed in self.renamed],
        }

    def _beside(self, body: Body) -> dict[str, Any]:
        """What the files say of a body besides the record: its title, and who they write into its chair
        without an account."""
        beside: dict[str, Any] = {}
        if body.id in self.titles:
            beside["title"] = self.titles[body.id]
        if body.id in self.without_account:
            person = self.without_account[body.id]
            beside["without_account"] = {"name": person.name, "email": person.email}
        return beside


def _lists(body: Body, listed_as: str) -> dict[str, str]:
    """A body's mailing lists, as the record's facts name them (`record.mail_lists`): its private list, its
    development list and the apache.org subdomain they are on, each where there is one - which an office
    never is. The rest of BAT takes them from here rather than knowing the rule. Keyed, as BAT core keys a
    committee, by the slug of the name section 1 lists it under, which the yaml may key otherwise."""
    private, dev = record.mail_lists(slugs.slugify_committee(listed_as), body.kind, body.site, body.mail)
    subdomain = record.list_subdomain(body.kind, body.site, body.mail)
    lists = {"private_list": private, "dev_list": dev, "list_subdomain": subdomain}
    return {key: value for key, value in lists.items() if value is not None}


def _yaml_names(bodies: dict[str, Body], layout: Layout) -> dict[str, str]:
    """The `:name` the yaml writes for each body it has an entry for, as the record renders it."""
    return {
        entry.id: str(hint.render(bodies[entry.id].name))
        for entry in layout.yaml_entries
        if entry.id in bodies
        for key, hint in entry.values
        if key == ":name"
    }


def current_in(bodies: dict[str, Body], layout: Layout, renamed: list[Renamed]) -> Current:
    """What `current` answers for a record and its layout - read from the files, or the record's own."""
    return Current(
        listed=rendering.listed(bodies, layout),
        titles=_yaml_names(bodies, layout),
        written=layout.people(),
        periods={heading: list(names) for heading, names in layout.periods.items()},
        next_month=list(layout.next_month),
        renamed=renamed,
        in_yaml=[entry.id for entry in layout.yaml_entries],
        without_account={
            row.id: row.person for rows in layout.tables.values() for row in rows if row.person.uid is None
        },
    )


def _of_record(roster: store.Roster) -> Current:
    layout = roster.layout
    if layout is None:
        raise ValueError("the roster has never been seeded")
    yaml_names = _yaml_names(roster.bodies, layout)
    renamed = [
        dataclasses.replace(body, name=yaml_names.get(body.id, body.name))
        for body in names.of_record(roster.bodies.values())
    ]
    return current_in(roster.bodies, layout, renamed)


async def current(*, recorded: bool = False) -> Current:
    """Every body section 1 lists today, with its people. Of record, the record's; until then the files'
    as the working copy has them, read afresh - so an edit made by svn is seen at once, as `listed` is.

    Raises what reading the files raises - `READING_ERRORS` - where they cannot be read into a record.
    `recorded` answers the record as it was last read instead, for a caller that has nothing at all to
    go on: it may be older than the files, so it is never the answer to an error by default."""
    if config.get().roster.of_record or recorded:
        roster = await store.load()
        if roster.layout is not None:
            return _of_record(roster)
        _LOGGER.warning("roster: never seeded - reading the bodies from the files")
    ci_txt, ci_yaml = await working_copy.get().load_ci()
    found, layout = committee_info.read(ci_txt, ci_yaml)
    return current_in(found, layout, names.of_committee_info(ci_yaml))


async def read_again() -> None:
    """`feed.reread`, for a caller that wants a newer reading and not the roster: files that cannot be read into
    a record are logged, not raised, and leave the last reading in place (`client.refresh`, and the route that
    answers it). Nothing while the roster is read-only, since a reading writes the record: the last reading stays in
    place, as where the files cannot be read."""
    from app.roster import feed

    if (reason := await read_only.refusal()) is not None:
        _LOGGER.info("roster: read-only, not reading the files again (%s)", reason)
        return
    try:
        await feed.reread()
    except READING_ERRORS as error:
        _LOGGER.warning("roster: could not read the files again: %s", error)
