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

"""committee-info.txt and committee-info.yaml, read into the roster record and its layout.

Reading splits the two files into two things: the **record** (`app.roster.record`) - which bodies
exist, who chairs and holds and sits on them, since when - and the **layout** (`app.roster.layout`),
which is everything else the files carry. `app.roster.rendering` puts them back together.

Where the record alone would render something other than what the file says, the layout is making up
for a fact the record is missing, and `gaps` names every such place: that list is the migration's
to-do, and empty is the bar for making the record the thing of record.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Final

import yaml

from app import slugs
from app.committee_info_file.model import CommitteeInfoYaml
from app.roster.layout import (
    CARRIED_KEYS,
    PMC_SECTION,
    TABLES,
    YAML_KEYS,
    Block,
    Hint,
    Layout,
    MemberRow,
    Person,
    TableRow,
    YamlEntry,
    established_text,
    month_of,
    yaml_value,
)
from app.roster.record import BOARD, BOARD_NAME, DAY_OR_MONTH_PATTERN, DAY_PATTERN, Body, Former, Kind, Membership

if TYPE_CHECKING:
    from app.committee_info_file.model import CommitteeInfo
    from app.committee_info_file.sections import CommitteeMembership

_RE_ISO_DATE: Final = re.compile(DAY_PATTERN)
_RE_DAY_OR_MONTH: Final = re.compile(DAY_OR_MONTH_PATTERN)
_HOST: Final = r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+"
_RE_MAIL: Final = re.compile(rf"(?:[A-Za-z0-9._+-]+@)?{_HOST}")
"""A plain `local@host` address or a hostname: what a body's lists can be named from (`Body.mail`)."""


class ReadingError(ValueError):
    """The files say something the record cannot hold - two bodies under one id, say."""


def _as_date(value: Any) -> str | None:
    if value is None:
        return None
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    return text if _RE_DAY_OR_MONTH.match(text) else None


def dump(data: dict[str, Any]) -> str:
    """The yaml as BAT writes it, in the order it is given."""
    return yaml.dump(data, width=100, sort_keys=False)


def _between_sections(yaml_text: str, header: str | None, footer: str | None, data: dict[str, Any]) -> list[str] | None:
    """What follows each section's dump in the file, or None where one cannot be found in it."""
    body = yaml_text
    if header and body.startswith(header + "\n"):
        body = body[len(header) + 1 :]
    if footer and body.endswith(footer):
        body = body[: -len(footer)]
    chunks = [dump({section: value}) for section, value in data.items()]
    between: list[str] = []
    position = 0
    for index, chunk in enumerate(chunks):
        if not body.startswith(chunk, position):
            return None
        position += len(chunk)
        following = body.find(chunks[index + 1], position) if index + 1 < len(chunks) else len(body)
        if following < 0:
            return None
        between.append(body[position:following])
        position = following
    return between


class _Reader:
    """One reading of the two files, section by section, into one set of bodies."""

    def __init__(self, ci_yaml: CommitteeInfoYaml) -> None:
        self.ci_yaml = ci_yaml
        self.bodies: dict[str, Body] = {}
        self.yaml_sections = [key for key, value in ci_yaml.data.items() if isinstance(value, dict)]
        self._yaml_ids: dict[str, str] = {}
        for _, cttee_id, info in self._yaml_entries():
            if info.get(":name"):
                self._yaml_ids.setdefault(str(info[":name"]), cttee_id)
        self._ids_by_name: dict[str, str] = {}
        self._listed: set[str] = set()
        """The ids section 1 lists: a body there exists today, whatever the yaml says of it."""

    def _yaml_entries(self) -> list[tuple[str, str, dict[str, Any]]]:
        return [
            (section, str(cttee_id), info)
            for section in self.yaml_sections
            for cttee_id, info in self.ci_yaml.data[section].items()
            if isinstance(info, dict)
        ]

    def _id_for(self, name: str, kind: Kind) -> str:
        """The yaml's own id for a committee, which is not always what its name slugifies to -
        `climate` is `openclimateworkbench` there."""
        if not kind.is_office and name in self._yaml_ids:
            return self._yaml_ids[name]
        return slugs.slugify_committee(name)

    def tables(self, ci_text: CommitteeInfo) -> dict[str, list[TableRow]]:
        tables: dict[str, list[TableRow]] = {}
        for attr, kind in TABLES:
            tables[attr] = [self._table_row(entry, kind) for entry in getattr(ci_text.committees, attr)]
        self._ids_by_name = {body.name: body.id for body in self.bodies.values()}
        return tables

    def directors(self, ci_text: CommitteeInfo) -> list[Person] | None:
        """The directors table, as the board's members - or None where the file has none, and the
        record then no board. A row not written `Name (uid)` is refused rather than read as a director
        who left."""
        section = ci_text.committees
        if section.unreadable_directors:
            rows = "; ".join(repr(line) for _, line in section.unreadable_directors)
            raise ReadingError(f"the directors table has rows not written 'Name (uid)': {rows}")
        if section.directors is None:
            return None
        if BOARD in self.bodies:
            raise ReadingError(f"'{BOARD_NAME}' and '{self.bodies[BOARD].name}' are both {BOARD}")
        self.bodies[BOARD] = Body(
            id=BOARD, kind=Kind.BOARD, name=BOARD_NAME, pmc=[Membership(uid=row.uid) for row in section.directors]
        )
        return [Person(uid=row.uid, name=row.name, email="") for row in section.directors]

    def _table_row(self, entry: Any, kind: Kind) -> TableRow:
        person_name, email = (
            (entry.officer_name, entry.officer_email) if kind.is_office else (entry.chair_name, entry.chair_email)
        )
        body_id = self._id_for(entry.name, kind)
        if body_id in self.bodies:
            other = self.bodies[body_id]
            raise ReadingError(f"'{entry.name}' ({kind}) and '{other.name}' ({other.kind}) are both {body_id}")
        uid = entry.officer_uid if kind.is_office else entry.chair_uid
        self._listed.add(body_id)
        self.bodies[body_id] = Body(
            id=body_id,
            kind=kind,
            name=entry.name,
            chair=None if kind.is_office else uid,
            holder=uid if kind.is_office else None,
        )
        return TableRow(
            id=body_id,
            name=Hint(expected=entry.name, written=entry.name),
            person=Person(uid=uid, name=person_name, email=email),
        )

    def blocks(self, ci_text: CommitteeInfo) -> list[Block]:
        return [self._block(block) for block in ci_text.membership.committees]

    def _block(self, block: CommitteeMembership) -> Block:
        body_id = self._ids_by_name.get(block.name) or self._id_for(block.name, Kind.PMC)
        body = self.bodies.get(body_id) or self.bodies.setdefault(
            body_id, Body(id=body_id, kind=Kind.PMC, name=block.name)
        )
        rows: list[MemberRow] = []
        for member in block.members:
            joined = member.added if _RE_ISO_DATE.match(member.added) else None
            if member.uid is not None:
                body.pmc.append(Membership(uid=member.uid, joined=joined))
            rows.append(
                MemberRow(
                    person=Person(uid=member.uid, name=member.name, email=member.email),
                    added=Hint(expected=joined, written=member.added),
                    remark=member.remark,
                )
            )
        if not body.kind.is_office:
            # an office's block is headed with when its advisory committee began: no fact of the office's
            body.established = month_of(block.established)
        return Block(
            id=body_id,
            name=Hint(expected=body.name, written=block.name),
            # what the record renders it as is settled once the yaml has been read: see `read`
            established=Hint(written=block.established),
            remark=block.remark,
            rows=rows,
            columns=block.columns,
        )

    def yaml(self) -> list[YamlEntry]:
        entries: list[YamlEntry] = []
        for section, body_id, info in self._yaml_entries():
            kind = Kind.PMC if section == PMC_SECTION else Kind.BOARD_COMMITTEE
            body = self.bodies.get(body_id) or self.bodies.setdefault(
                body_id, Body(id=body_id, kind=kind, name=str(info.get(":name") or body_id))
            )
            _read_yaml_facts(body, info, listed=body_id in self._listed)
            values = [
                (str(key), Hint(expected=yaml_value(body, str(key)) if key in YAML_KEYS else None, written=value))
                for key, value in info.items()
            ]
            entries.append(YamlEntry(id=body_id, section=section, values=values))
        return entries


def _read_yaml_facts(body: Body, info: dict[str, Any], *, listed: bool) -> None:
    """The yaml's facts about a body, where the text file did not already settle them. A body section 1
    `listed` is current, which a `:retired` in the yaml does not undo: the layout keeps it as written."""
    body.site = info.get(":site") or body.site
    mail = info.get(":mail")
    # anything else is carried as written, and `gaps` names it: no list is derived from it
    body.mail = mail if isinstance(mail, str) and _RE_MAIL.fullmatch(mail) else body.mail
    body.description = info.get(":description") or body.description
    body.comment = info.get(":comment") or body.comment
    body.merged_into = info.get(":merged_into") or body.merged_into
    body.established = _as_date(info.get(":established_date")) or _as_date(info.get(":established")) or body.established
    retired = _as_date(info.get(":retired_date")) or _as_date(info.get(":retired"))
    if body.kind.is_office:
        # the committee of this id ended the day it became the office the text file lists - which is
        # not the office ending: an office has no `:retired` of its own
        body.office_since = retired or body.office_since
    elif not listed:
        body.retired = retired or body.retired
    previous = info.get(":previous_name")
    if previous:
        body.former = [Former(id=slugs.slugify(str(previous), ""), name=str(previous))]


def section_1(ci_text: CommitteeInfo, ci_yaml: CommitteeInfoYaml | None = None) -> list[tuple[Body, str]]:
    """The bodies section 1's tables list, and the name each is listed under, read from those tables
    alone - which are what say a body exists. Nothing else in either file decides it, so a director
    written without a uid or a yaml that will not parse is not a reason to say nothing about it.

    Each under the slug of its name, or, given `ci_yaml`, under the yaml's own id where it has one -
    the id the record keeps it by. The yaml then names ids and nothing else: a body it calls retired
    is still listed while section 1 lists it."""
    reader = _Reader(ci_yaml if ci_yaml is not None else CommitteeInfoYaml())
    tables = reader.tables(ci_text)
    return [(reader.bodies[row.id], row.name.written) for attr, _ in TABLES for row in tables[attr]]


def holders(ci_text: CommitteeInfo) -> dict[str, str]:
    """`{id: who chairs or holds it}` for every body section 1's tables list, by the name the file
    writes - which is all a snapshot from 2004 has: the roster has long since forgotten its people.

    Read leniently, for the checks that hold the minutes against the file's history: not into the
    record, which refuses an address that is not a uid and two rows under one id. Either would take
    the whole snapshot out of a bracket the check draws round every body in it, so of two rows the
    later answers, and the rest of the snapshot is read.
    """
    return {
        slugs.slugify_committee(entry.name): entry.officer_name if kind.is_office else entry.chair_name
        for attr, kind in TABLES
        for entry in getattr(ci_text.committees, attr)
    }


def read(
    ci_text: CommitteeInfo, ci_yaml: CommitteeInfoYaml, yaml_text: str | None = None
) -> tuple[dict[str, Body], Layout]:
    """Both files, as the record and the layout that renders them back.

    `yaml_text` is the yaml file as it stands, for what lies between its sections - which the parsed
    data does not carry and no dump writes. Without it the sections are rendered as one dump.
    """
    reader = _Reader(ci_yaml)
    tables = reader.tables(ci_text)
    directors = reader.directors(ci_text)
    blocks = reader.blocks(ci_text)
    yaml_entries = reader.yaml()

    for block in blocks:
        body = reader.bodies[block.id]
        # an office's as written, since the record holds no date of it (`rendering._started`)
        written = block.established.written if body.kind.is_office else None
        block.established.expected = written or established_text(body.established)

    layout = Layout(
        header=ci_text.header,
        committees_footer=ci_text.committees.footer,
        name_widths=dict(ci_text.committees.name_widths),
        tables=tables,
        periods={heading: list(names) for heading, names in ci_text.reporting.reporting_period.items()},
        next_month=list(ci_text.reporting.next_month),
        directors=directors,
        membership_header=ci_text.membership.header,
        blocks=blocks,
        yaml_header=ci_yaml.header,
        yaml_footer=ci_yaml.footer,
        yaml_sections=reader.yaml_sections,
        yaml_entries=yaml_entries,
        yaml_between=(
            _between_sections(yaml_text, ci_yaml.header, ci_yaml.footer, ci_yaml.data)
            if yaml_text is not None
            else None
        ),
        known=list(reader.bodies),
    )
    return reader.bodies, layout


def _table_gaps(bodies: dict[str, Body], layout: Layout) -> list[str]:
    """A chair or holder the file names and the record does not hold: rendering would still write the
    row as it was, from the layout, so only this sees the record has lost it."""
    found = []
    for rows in layout.tables.values():
        for row in rows:
            body = bodies.get(row.id)
            held = (body.holder if body.kind.is_office else body.chair) if body else None
            if held != row.person.uid:
                found.append(f"{row.id}: the file names {row.person.email!r}, the record holds {held!r}")
    return found


def _heading_gaps(body: Body | None, block: Block) -> list[str]:
    """A heading that is a plain date and not the month the record holds - the yaml's, where it says one. A
    heading in words of its own is the file's to say, and carried as written (`Block`)."""
    written = month_of(block.established.written)
    if written is None or body is None or body.kind.is_office:
        return []
    held = body.established[:7] if body.established else None
    if written == held:
        return []
    return [f"{block.id}: established written as {block.established.written!r}, the record says {held!r}"]


def _roster_gaps(body: Body | None, block: Block) -> list[tuple[str, bool]]:
    """A block's gaps, each with whether it is a member the record does not hold."""
    found = [(gap, False) for gap in _heading_gaps(body, block)]
    members = {m.uid for m in body.pmc if m.current} if body else set()
    for row in block.rows:
        if row.person.uid is None:
            found.append((f"{block.id}: a member with no account: {row.person.email!r}", True))
        elif row.person.uid not in members:
            found.append((f"{block.id}: {row.person.uid} is on the file's roster and not the record's", True))
        elif row.added.expected is None:
            found.append((f"{block.id}: {row.person.uid} joined {row.added.written!r}, which is not a date", False))
    return found


def _yaml_gaps(entry: YamlEntry) -> list[str]:
    found = []
    for key, hint in entry.values:
        if key in CARRIED_KEYS:
            continue
        if key not in YAML_KEYS:
            found.append(f"{entry.id}: yaml key {key} is not in the record")
        elif hint.expected != hint.written and key != ":name":
            found.append(f"{entry.id}: yaml {key} is {hint.written!r}, the record says {hint.expected!r}")
    return found


def gaps(bodies: dict[str, Body], layout: Layout) -> list[str]:
    """Every place the files say something the record does not hold, and rendering hides it.

    Rendering an unchanged record writes what the layout remembers, so a round trip alone cannot tell
    a record that holds a fact from one that lost it. This can: each entry is a fact the record is
    missing or one it reads differently from the file. Names and addresses are not among them - those
    are the records service's, and the layout is where they live until it exists. Nor is what the
    layout carries as the file wrote it and the record does not model: a section 3 heading in words of
    its own (`Block`), `CARRIED_KEYS`, and a yaml `:name` other than the one section 1 lists - "Security"
    beside "Security Team" - which is kept until the record renames the body.
    """
    return [gap for gap, _person in _gaps(bodies, layout)]


def missing_people(bodies: dict[str, Body], layout: Layout) -> list[str]:
    """The gaps that are a person: a chair, an officer or a PMC member the files name and the record does
    not hold. Empty says that nobody the files name is missing from the record."""
    return [gap for gap, person in _gaps(bodies, layout) if person]


def _gaps(bodies: dict[str, Body], layout: Layout) -> list[tuple[str, bool]]:
    """`gaps`, each with whether it is a person the record does not hold."""
    found = [(gap, True) for gap in _table_gaps(bodies, layout)]
    found += [gap for block in layout.blocks for gap in _roster_gaps(bodies.get(block.id), block)]
    found += [(gap, False) for entry in layout.yaml_entries for gap in _yaml_gaps(entry)]
    return found
