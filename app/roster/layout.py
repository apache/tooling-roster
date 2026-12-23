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

"""What committee-info.txt and .yaml carry that is not a fact about the Foundation's bodies.

The name and address written beside each uid, remarks, table order, column widths, headers, the
"Next month" list. `app.roster.committee_info` reads it out of the files alongside the record, and
`app.roster.rendering` puts the two back together. Nobody else reads it.
"""

import re
from typing import TYPE_CHECKING, Any, Final

import pydantic

from app.committee_info_file.sections import (  # noqa: TC001 - pydantic reads the annotations at runtime
    MemberColumns,
    Reporting,
)
from app.roster.record import Body, Kind

if TYPE_CHECKING:
    from collections.abc import Callable

TABLES: Final[tuple[tuple[str, Kind], ...]] = (
    ("pmcs", Kind.PMC),
    ("board_committees", Kind.BOARD_COMMITTEE),
    ("president_committees", Kind.PRESIDENTS_COMMITTEE),
    ("executive_officers", Kind.EXECUTIVE_OFFICE),
    ("additional_officers", Kind.ADDITIONAL_OFFICE),
)
"""Section 1's tables, by the attribute of `CommitteesSection` holding each, and what kind of body is in it."""

PMC_SECTION: Final[str] = ":tlps"
OTHER_SECTION: Final[str] = ":cttees"

_RE_ESTABLISHED: Final = re.compile(r"^est\. (?P<month>\d{1,2})/(?P<year>\d{4})$")


def _month(value: str | None) -> str | None:
    return value[0:7] if value else None


def _day(value: str | None) -> str | None:
    return value if value and len(value) == 10 else None


_YAML_VALUES: Final[dict[str, Callable[[Body], Any]]] = {
    ":name": lambda body: body.name,
    ":mail": lambda body: body.mail,
    ":description": lambda body: body.description,
    ":site": lambda body: body.site,
    ":established": lambda body: _month(body.established),
    ":established_date": lambda body: _day(body.established),
    ":retired": lambda body: _month(body.office_since if body.kind.is_office else body.retired),
    ":retired_date": lambda body: _day(body.office_since if body.kind.is_office else body.retired),
    ":merged_into": lambda body: body.merged_into,
    ":previous_name": lambda body: next((f.name for f in reversed(body.former) if f.name != body.name), None),
    ":comment": lambda body: body.comment,
}
"""The yaml keys the record accounts for, in the order `CommitteeInfoYaml.add_pmc` and `retire_pmc`
write them - `:mail`, which neither writes, after the name - and what each renders from. A key outside these
is carried verbatim, and named by `gaps` unless it is one of `CARRIED_KEYS`.

An office ending renders no `:retired`: `TerminateOffice` writes the text file only, and the yaml entry
an office shares its id with - the committee of the same name - says nothing about it. An office a committee
became renders that committee's retirement, the day it became the office (`Body.office_since`).

`:previous_name` is the newest name the body went by that is not its name now: a former entry under its own name
is an id it moved from, as Responsible AI moved from `responsibleai` (migration 0010), and no name it had."""

YAML_KEYS: Final[tuple[str, ...]] = tuple(_YAML_VALUES)

CARRIED_KEYS: Final[tuple[str, ...]] = (":diary",)
"""The yaml keys the layout carries verbatim and the record does not model: what happened to a body,
told in the yaml's own words. Not named by `gaps`, as a key outside `YAML_KEYS` otherwise is."""


def yaml_value(body: Body, key: str) -> Any:
    render = _YAML_VALUES.get(key)
    return render(body) if render is not None else None


def established_text(established: str | None) -> str | None:
    """How section 3 writes an establishment: `est. 01/2002`."""
    if established is None:
        return None
    return f"est. {established[5:7]}/{established[0:4]}"


def month_of(text: str) -> str | None:
    """The month a section 3 heading names, where it is a plain date: `est. 01/2002`, or `est. 5/2019` with the
    month in one digit. None for a heading in words of its own, which the layout carries as written."""
    match = _RE_ESTABLISHED.match(text)
    if match is None or not 1 <= int(match.group("month")) <= 12:
        return None
    return f"{match.group('year')}-{int(match.group('month')):02d}"


class Hint(pydantic.BaseModel):
    """What the file wrote, and what the record said when it did.

    Rendered as written only while the record still says the same, so an unchanged record renders
    the file it came from and a changed fact renders from the record.
    """

    expected: Any = None
    written: Any = None

    def render(self, value: Any) -> Any:
        return self.written if value == self.expected else value


class Person(pydantic.BaseModel):
    uid: str | None
    name: str
    email: str


class TableRow(pydantic.BaseModel):
    id: str
    name: Hint
    person: Person


class MemberRow(pydantic.BaseModel):
    person: Person
    added: Hint
    remark: str | None = None


class Block(pydantic.BaseModel):
    """One PMC's roster in section 3.

    The heading is carried as written while the record's establishment is what it was. A heading in words of
    its own - "est. 12/2000, reestablished 10/2002" - is the file's to say, and not a date the record lacks;
    one that is a plain date is read into the record, and `gaps` names it where the record holds another."""

    id: str
    name: Hint
    established: Hint
    remark: str | None = None
    rows: list[MemberRow] = pydantic.Field(default_factory=list)
    columns: MemberColumns | None = None
    """The columns the block's rows are in, where they are not BAT's own (`MemberColumns`)."""


class YamlEntry(pydantic.BaseModel):
    id: str
    section: str
    values: list[tuple[str, Hint]]


class Layout(pydantic.BaseModel):
    """Everything the two files carry that is not a fact about the Foundation's bodies."""

    header: str
    committees_footer: str
    name_widths: dict[str, int]
    tables: dict[str, list[TableRow]]
    periods: dict[str, list[str]] = pydantic.Field(default_factory=dict)
    next_month: list[Reporting] = pydantic.Field(default_factory=list)
    """Section 2, as written: the reporting schedule and the next-month list are BAT's, not the
    record's (`app.actions.reporting_schedule`). Kept only to render the file back while it still
    carries them - which `roster.reporting_section` says - and empty once it does not."""
    directors: list[Person] | None = None
    """The directors table as written, or None where the file has none - and the record then no board."""
    membership_header: str
    blocks: list[Block]
    yaml_header: str | None = None
    yaml_footer: str | None = None
    yaml_sections: list[str] = pydantic.Field(default_factory=list)
    yaml_entries: list[YamlEntry] = pydantic.Field(default_factory=list)
    yaml_between: list[str] | None = None
    """What the file has after each section's dump - the blank line before `:tlps:`, which no dump
    writes. None where a section's dump could not be found in the file, and then it is dumped whole."""
    known: list[str] = pydantic.Field(default_factory=list)
    """The bodies the files had when read. The renderer adds a row, a roster or an entry only for a
    body that is not among them: one the files knew and gave no roster to has none."""

    def people(self) -> dict[str, Person]:
        """The name and address each uid is written with, first occurrence first, for a person the
        record places somewhere the file never had them."""
        written = [row.person for rows in self.tables.values() for row in rows]
        written += [member.person for block in self.blocks for member in block.rows]
        found: dict[str, Person] = {}
        for person in written:
            if person.uid is not None:
                found.setdefault(person.uid, person)
        return found
