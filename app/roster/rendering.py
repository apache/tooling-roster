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

"""The roster record and its layout, rendered back into committee-info.txt and committee-info.yaml.

A value the layout remembers is written as the file had it only while the record still says what it
said when the file was read (`layout.Hint`), so an unchanged record renders the files it came from
byte for byte and a changed fact renders from the record.

New bodies and people are placed the way BAT's own apply places them - a new PMC in name order, a
renamed one re-sorted in the tables - so the renderer and the apply agree about the file while both
exist. The yaml is the exception, and the apply's: `CommitteeInfoYamlSerializer` sorts keys, and this
keeps the file's order.

Section 2 is not the record's. It is rendered as it was read, while the file still carries it.
"""

from __future__ import annotations

import bisect
import io
import logging
from typing import TYPE_CHECKING, Any, Final

from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml
from app.committee_info_file.sections import (
    CommitteeMember,
    CommitteeMembership,
    CommitteeMembershipSection,
    CommitteesSection,
    CommitteeSummary,
    DirectorSummary,
    OfficeSummary,
    ReportingSection,
)
from app.committee_info_file.serializer import CommitteeInfoSerializer, unread_lines
from app.roster import committee_info
from app.roster.committee_info import dump
from app.roster.layout import (
    OTHER_SECTION,
    PMC_SECTION,
    TABLES,
    YAML_KEYS,
    Block,
    Layout,
    MemberRow,
    Person,
    YamlEntry,
    established_text,
    yaml_value,
)
from app.roster.record import BOARD, VACANT, Body, Kind

if TYPE_CHECKING:
    from app.roster.layout import TableRow

_LOGGER: Final = logging.getLogger(__name__)


class UnnamedError(Exception):
    """Somebody the files have never written is to be written into them, and the directory cannot say their name
    just now, nor said it before: a uid written for a name would stay in the files for good, as the name the files
    then write them with (`render_models`)."""


_DIRECTORY_NAMES: dict[str, str] = {}
"""The public names the directory last gave, by uid: what BAT's own roster held until it read the directory again,
and what stands while the directory cannot answer."""


def _written_for(bodies: dict[str, Body]) -> set[str]:
    """Each uid the files write for these bodies: the chairs, the holders, and the PMCs' members still on them."""
    uids = {uid for body in bodies.values() for uid in (body.chair, body.holder) if uid is not None}
    uids |= {member.uid for body in bodies.values() for member in body.pmc if member.left is None}
    return uids


async def named(bodies: dict[str, Body], layout: Layout) -> dict[str, Person]:
    """Whoever the renderer is to write that the files have never written: the public name the directory gives -
    never a legal one - with the apache.org address the file writes for a new row. Anyone the files did write keeps
    the name written there (`render_models`), so the directory is asked only where somebody is new to them; somebody
    it names by their uid, for want of a public name, is left out, as a uid is no name to write. A directory that
    cannot answer leaves the names it gave last; `UnnamedError` where it never named somebody who needs a name."""
    from asfauthz.quart.service_http import RefusedError, UnavailableError

    from app.directory import client as directory

    unwritten = _written_for(bodies) - layout.people().keys() - {VACANT}
    if not unwritten:
        return {}
    try:
        known = await directory.known()
    except (UnavailableError, RefusedError) as error:
        if unknown := sorted(unwritten - _DIRECTORY_NAMES.keys()):
            raise UnnamedError(f"the directory cannot name {', '.join(unknown)} just now: {error}") from error
        _LOGGER.warning("roster: the directory cannot answer, writing the names it gave last: %s", error)
    else:
        _DIRECTORY_NAMES.clear()
        _DIRECTORY_NAMES.update({uid: person.name for uid, person in known.items() if person.name})
    return {
        uid: Person(uid=uid, name=name, email=f"{uid}@apache.org")
        for uid in unwritten
        if (name := _DIRECTORY_NAMES.get(uid)) and name != uid
    }


def _body_for(bodies: dict[str, Body], body_id: str) -> Body | None:
    """The body the files knew as `body_id`, under whatever id it has now - a rename moves it."""
    return bodies.get(body_id) or next((b for b in bodies.values() if any(f.id == body_id for f in b.former)), None)


def _person_for(uid: str | None, row: Person | None, people: dict[str, Person]) -> Person:
    if row is not None and row.uid == uid:
        return row
    if uid is None:
        return row or Person(uid=None, name="", email="")
    if uid == VACANT:
        # as a vacancy the files have written before, where they have one
        return people.get(uid) or Person(uid=uid, name="Vacant", email=f"{uid}@apache.org")
    return people.get(uid) or Person(uid=uid, name=uid, email=f"{uid}@apache.org")


def _new(bodies: dict[str, Body], layout: Layout, placed: set[str], kind: Kind) -> list[Body]:
    """The current bodies of this kind the files never had, in name order - and an office a committee
    became, which the files had as that committee."""
    return sorted(
        (
            b
            for b in bodies.values()
            if b.kind == kind
            and b.current
            and b.id not in placed
            and (b.id not in layout.known or b.office_since is not None)
        ),
        key=lambda b: b.name,
    )


# --- committee-info.txt, section 1 --------------------------------------------------------------


def _table_entry(body: Body, name: str, row: Person | None, people: dict[str, Person]) -> Any:
    uid = body.holder if body.kind.is_office else body.chair
    person = _person_for(uid, row, people)
    if body.kind.is_office:
        return OfficeSummary(name=name, officer_name=person.name, officer_email=person.email)
    return CommitteeSummary(name=name, chair_name=person.name, chair_email=person.email)


def _table_rows(bodies: dict[str, Body], layout: Layout, attr: str, kind: Kind) -> list[tuple[Body, TableRow | None]]:
    """The bodies one table of section 1 holds: each row the files had whose body is still current and
    of that kind, then the bodies the files never had - those with no row."""
    found: list[tuple[Body, TableRow | None]] = []
    for row in layout.tables.get(attr, []):
        body = _body_for(bodies, row.id)
        if body is None or not body.current or body.kind != kind:
            continue
        found.append((body, row))
    placed = {body.id for body, _ in found}
    found += [(body, None) for body in _new(bodies, layout, placed, kind)]
    return found


def listed(bodies: dict[str, Body], layout: Layout) -> list[tuple[Body, str]]:
    """Every body section 1 lists, and the name it is listed under - the tables `render_txt` writes, in
    the order it writes them, without writing them. Section 1 is what says which committees and offices
    exist today."""
    found: list[tuple[Body, str]] = []
    for attr, kind in TABLES:
        entries: list[tuple[Body, str]] = []
        moved: list[tuple[Body, str]] = []
        for body, row in _table_rows(bodies, layout, attr, kind):
            name = row.name.render(body.name) if row is not None else body.name
            (moved if row is None or name != row.name.written else entries).append((body, name))
        for entry in moved:
            # as `_render_table` places them: the PMC table in name order, the others added at the end
            if kind == Kind.PMC:
                bisect.insort(entries, entry, key=lambda x: x[1])
            else:
                entries.append(entry)
        found += entries
    return found


def _render_table(
    bodies: dict[str, Body], layout: Layout, people: dict[str, Person], attr: str, kind: Kind
) -> list[Any]:
    entries: list[Any] = []
    moved: list[Any] = []
    for body, row in _table_rows(bodies, layout, attr, kind):
        if row is None:
            moved.append(_table_entry(body, body.name, None, people))
            continue
        entry = _table_entry(body, row.name.render(body.name), row.person, people)
        (moved if entry.name != row.name.written else entries).append(entry)

    for entry in moved:
        # the PMC table is held in name order; the others are the file's own order, added to at the end
        if kind == Kind.PMC:
            bisect.insort(entries, entry, key=lambda x: x.name)
        else:
            entries.append(entry)
    return entries


def _render_tables(bodies: dict[str, Body], layout: Layout, people: dict[str, Person]) -> CommitteesSection:
    section = CommitteesSection(footer=layout.committees_footer, name_widths=dict(layout.name_widths))
    for attr, kind in TABLES:
        setattr(section, attr, _render_table(bodies, layout, people, attr, kind))
    section.directors = _render_directors(bodies, layout, people)
    return section


def _render_directors(
    bodies: dict[str, Body], layout: Layout, people: dict[str, Person]
) -> list[DirectorSummary] | None:
    """The board's directors now, in the order the record has them: the file's, then each seated since."""
    board = bodies.get(BOARD)
    if board is None or not board.current:
        return None
    written = {person.uid: person for person in layout.directors or []}
    return [
        DirectorSummary(name=(written.get(m.uid) or _person_for(m.uid, None, people)).name, uid=m.uid)
        for m in board.pmc
        if m.current
    ]


# --- committee-info.txt, section 2 --------------------------------------------------------------


def _render_reporting(layout: Layout) -> ReportingSection:
    """Section 2 as the file wrote it. The schedule is BAT's, not the record's, so nothing the record
    changes moves a body in it; the file stops carrying it with `roster.reporting_section`."""
    return ReportingSection(
        reporting_period={heading: list(names) for heading, names in layout.periods.items()},
        next_month=list(layout.next_month),
    )


# --- committee-info.txt, section 3 --------------------------------------------------------------


def _remembered(row: MemberRow, joined: str | None) -> CommitteeMember:
    return CommitteeMember(
        name=row.person.name, email=row.person.email, added=row.added.render(joined) or "", remark=row.remark
    )


def _render_members(body: Body, rows: list[MemberRow], people: dict[str, Person]) -> list[CommitteeMember]:
    by_uid: dict[str, list[MemberRow]] = {}
    for row in rows:
        by_uid.setdefault(row.person.uid or "", []).append(row)

    members: list[CommitteeMember] = []
    new: list[CommitteeMember] = []
    for membership in (m for m in body.pmc if m.current):
        remembered = by_uid.get(membership.uid)
        if remembered:
            members.append(_remembered(remembered.pop(0), membership.joined))
        else:
            person = _person_for(membership.uid, None, people)
            new.append(CommitteeMember(name=person.name, email=person.email, added=membership.joined or ""))

    # rows whose address carries no uid are not the record's to hold, and stay where they were
    for index, row in enumerate(rows):
        if row.person.uid is None:
            members.insert(min(index, len(members)), _remembered(row, row.added.expected))

    for member in new:
        bisect.insort(members, member, key=lambda x: x.name)
    return members


def _unlisted(bodies: dict[str, Body], placed: set[str]) -> list[Body]:
    """The offices with an advisory committee, and the board and President's committees with members, that
    the files never listed. Section 3 lists each as it lists a PMC, an advisory committee under the office's
    name; an office a PMC became has none, since its members left the PMC that day.

    A committee's block is headed with the month it was established, and the parser reads no heading
    without one, so a committee with no such month is given no member (`_headed_or_abort` in
    `app/roster/api/record.py`)."""

    def headed(b: Body) -> bool:
        return b.kind.is_office or (
            b.kind in (Kind.BOARD_COMMITTEE, Kind.PRESIDENTS_COMMITTEE) and b.established is not None
        )

    return sorted(
        (b for b in bodies.values() if headed(b) and b.current and b.members() and b.id not in placed),
        key=lambda b: b.name,
    )


def _started(body: Body) -> str | None:
    """When a body's section 3 block says it began: when it was established, or for an office that has no
    such day, when the first of its advisory committee joined. The parser reads no block without one."""
    if body.established is not None or not body.kind.is_office:
        return body.established
    return min((m.joined for m in body.pmc if m.current and m.joined), default=None)


def _heading(body: Body, block: Block) -> str:
    """The date heading a body's section 3 block. An office's is when its advisory committee began, which
    the record holds no date for: as written, wherever one is written, or every write would put the
    earliest member's day over a heading somebody wrote by hand."""
    if body.kind.is_office and block.established.written:
        return block.established.written
    return block.established.render(established_text(_started(body))) or ""


def _render_membership(
    bodies: dict[str, Body], layout: Layout, people: dict[str, Person]
) -> CommitteeMembershipSection:
    section = CommitteeMembershipSection(header=layout.membership_header)
    placed: set[str] = set()
    moved: list[CommitteeMembership] = []

    for block in layout.blocks:
        body = _body_for(bodies, block.id)
        if body is None or not body.current or (body.kind.is_office and not body.members()):
            continue
        placed.add(body.id)
        established = _heading(body, block)
        rendered = CommitteeMembership(
            name=block.name.render(body.name), established=established, remark=block.remark, columns=block.columns
        )
        rendered.members = _render_members(body, block.rows, people)
        (moved if rendered.name != block.name.written else section.committees).append(rendered)

    for body in _new(bodies, layout, placed, Kind.PMC) + _unlisted(bodies, placed):
        new = CommitteeMembership(name=body.name, established=established_text(_started(body)) or "")
        new.members = _render_members(body, [], people)
        moved.append(new)

    for block in moved:
        bisect.insort(section.committees, block, key=lambda x: x.name)
    return section


# --- committee-info.yaml ------------------------------------------------------------------------


def _added(body: Body, remembered: YamlEntry) -> list[str]:
    """The keys the record holds a value for that an entry the file has does not say."""
    seen = {key for key, _ in remembered.values}
    return [key for key in YAML_KEYS if key not in seen and yaml_value(body, key) is not None]


def _yaml_entry(body: Body, remembered: YamlEntry | None, *, with_additions: bool = True) -> dict[str, Any]:
    entry: dict[str, Any] = {}
    for key, hint in remembered.values if remembered else []:
        value = hint.written if key not in YAML_KEYS else hint.render(yaml_value(body, key))
        if value is not None:
            entry[key] = value
    if remembered is None:
        added = [key for key in YAML_KEYS if yaml_value(body, key) is not None]
    else:
        added = _added(body, remembered) if with_additions else []
    for key in added:
        entry[key] = yaml_value(body, key)
    return entry


def additions(bodies: dict[str, Body], layout: Layout) -> dict[tuple[str, Any], list[str]]:
    """What the record adds to the yaml entries the file has: `{(key, value): [id, ...]}`, in the file's order.

    A fact the record holds that the entry does not say - the month a committee was established, read
    from its section 3 block, where its entry has no `:established`. Rendered, the yaml says it; a round
    trip that asks whether the file comes back renders without them (`with_additions`) and says them
    apart, since they are the record being more complete than the file and not the file being lost."""
    found: dict[tuple[str, Any], list[str]] = {}
    for remembered in layout.yaml_entries:
        body = _body_for(bodies, remembered.id)
        if body is None:
            continue
        for key in _added(body, remembered):
            found.setdefault((key, yaml_value(body, key)), []).append(body.id)
    return found


def render_yaml_data(bodies: dict[str, Body], layout: Layout, *, with_additions: bool = True) -> dict[str, Any]:
    data: dict[str, Any] = {section: {} for section in layout.yaml_sections}
    placed: set[str] = set()
    for remembered in layout.yaml_entries:
        body = _body_for(bodies, remembered.id)
        if body is not None:
            placed.add(body.id)
            data.setdefault(remembered.section, {})[body.id] = _yaml_entry(
                body, remembered, with_additions=with_additions
            )

    for body in bodies.values():
        if body.id not in placed and not body.kind.is_office and body.id not in layout.known:
            section = PMC_SECTION if body.kind == Kind.PMC else OTHER_SECTION
            data.setdefault(section, {})[body.id] = _yaml_entry(body, None)
    return data


# --- both files ---------------------------------------------------------------------------------


def render_models(
    bodies: dict[str, Body], layout: Layout, people: dict[str, Person] | None = None
) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
    """The record as the two files' models - what BAT's own roster loads from, once it reads the record.

    `people` names whoever the files have never written (`named`). Anyone the files did write keeps the name and
    address written there.
    """
    known = (people or {}) | layout.people()
    ci_text = CommitteeInfo(
        header=layout.header,
        committees=_render_tables(bodies, layout, known),
        reporting=_render_reporting(layout),
        membership=_render_membership(bodies, layout, known),
    )
    ci_yaml = CommitteeInfoYaml(
        header=layout.yaml_header, footer=layout.yaml_footer, data=render_yaml_data(bodies, layout)
    )
    return ci_text, ci_yaml


def render_txt(
    bodies: dict[str, Body], layout: Layout, people: dict[str, Person] | None = None, *, with_reporting: bool = True
) -> str:
    ci_text, _ = render_models(bodies, layout, people)
    output = io.StringIO()
    CommitteeInfoSerializer(ci_text, with_reporting=with_reporting).serialize(output)
    return output.getvalue()


def render_yaml(bodies: dict[str, Body], layout: Layout, *, with_additions: bool = True) -> str:
    output = io.StringIO()
    if layout.yaml_header:
        output.write(layout.yaml_header + "\n")
    data = render_yaml_data(bodies, layout, with_additions=with_additions)
    if layout.yaml_between is not None and len(layout.yaml_between) == len(data):
        for (section, value), after in zip(data.items(), layout.yaml_between, strict=True):
            output.write(dump({section: value}) + after)
    else:
        output.write(dump(data))
    if layout.yaml_footer:
        output.write(layout.yaml_footer)
    return output.getvalue()


def unread(
    ci_text: CommitteeInfo, ci_yaml: CommitteeInfoYaml, txt: str, yaml_text: str | None
) -> tuple[list[str], list[str]]:
    """The lines of committee-info.txt and .yaml, as `txt` and `yaml_text`, that the record cannot carry:
    what a reading of the files of its own, rendered back, leaves out (`unread_lines`). Section 2 is
    carried where the file has one - taking it out is the record's own doing, once it is of record.

    A fresh reading, so what it finds is what no reading holds. What the record reads and then overrides
    by design - a body it ended, listed again by hand (`store._carry_over`) - is not among it."""
    bodies, layout = committee_info.read(ci_text, ci_yaml, yaml_text)
    rendered_txt = render_txt(bodies, layout, with_reporting=bool(ci_text.reporting.reporting_period))
    rendered_yaml = render_yaml(bodies, layout, with_additions=False)
    return unread_lines(txt, rendered_txt), unread_lines(yaml_text or "", rendered_yaml)
