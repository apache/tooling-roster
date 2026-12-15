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

import logging
import re
from typing import TYPE_CHECKING, Final

import aiofiles
import yaml

from app.committee_info_file.model import (
    CommitteeInfo,
    CommitteeInfoYaml,
    CommitteeMembershipSection,
    CommitteesSection,
    ReportingSection,
)
from app.committee_info_file.sections import (
    CommitteeMember,
    CommitteeMembership,
    CommitteeSummary,
    DirectorSummary,
    MemberColumns,
    OfficeSummary,
    Reporting,
)
from app.text_sections import create_idx, get_data_before_section, get_section, get_tail_data

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Mapping

_LOGGER = logging.getLogger(__name__)

_RE_SECTIONS: Final[re.Pattern[str]] = re.compile(r"^(?P<num>\d)\. (?P<name>[^\n]+)", re.MULTILINE)
_RE_COMMITTEES: Final[re.Pattern[str]] = re.compile(r"(The ASF also)? has the following (?P<type>[^:]*):")
_RE_COMMITTEE: Final[re.Pattern[str]] = re.compile(
    r"(?P<committee>[a-zA-Z].*[\w.)])\s{2,}(?P<chair>\w[^<\n]*) <(?P<email>[^>\n]*)>"
)
_RE_COMMITTEES_SECTION_3: Final[re.Pattern[str]] = re.compile(
    r"\* (?P<name>[^\n]+?)\s+\((?P<established>est\. \d+/\d+[^)]+)\)(?: (?P<remark>.+))?"
)
_RE_COMMITTEE_MEMBER: Final[re.Pattern[str]] = re.compile(
    r"(?P<name>\w[^<\n]*) <(?P<email>[^>\n]*)>\s*\[(?P<since>\d{4}-\d{2}-\d{2})](?: (?P<remark>.+))?"
)
_RE_DIRECTOR: Final[re.Pattern[str]] = re.compile(r"(?P<name>\S.*?) \((?P<uid>[a-z0-9][a-z0-9._-]*)\)")
"""A row of the directors table, the whole line: `Name (uid)`, unindented and with no address - see
`DirectorSummary`."""
_DIRECTORS_HEADING: Final[list[str]] = ["NAME", "----------"]
_DIRECTORS: Final[str] = "Directors"
_RE_REPORTING_PERIODS: Final[re.Pattern[str]] = re.compile(r"(?P<months>(?:\w+(?:, )?){4})\n-{20,99}")
_RE_REPORTING_NEXT_MONTH: Final[re.Pattern[str]] = re.compile(r"Next month\n-{5,20}")

_RE_REPORTING_COMMITTEE: Final[re.Pattern[str]] = re.compile(r"(?P<committee>[a-zA-Z].*[\w.)])")
_RE_REPORTING_COMMITTEE_NEXT_MONTH: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?P<committee>[a-zA-Z][^#\n]*[\w.)])(?: *# (?P<remark>[^\n]+))?", re.MULTILINE
)

_RE_YAML_CONTENT: Final[re.Pattern[str]] = re.compile(
    r"^(?P<header>.*?)(?<=---\n)(?P<yaml>.*)(?=\.\.\.\n)(?P<footer>.*)$", re.DOTALL
)

#: The row that heads a table. Its two columns say how wide the name column is: the writer puts
#: the padded name and then two spaces, so the padding is the label plus the gap less those two.
_RE_TABLE_HEADING: Final[re.Pattern[str]] = re.compile(
    r"^ *(?P<label>NAME|Office)(?P<gap> {2,})(?:CHAIR|Officer) *$", re.MULTILINE
)


def _add_pmc(section: CommitteesSection, name: str, chair_name: str, chair_email: str) -> None:
    section.pmcs.append(CommitteeSummary(name=name, chair_name=chair_name, chair_email=chair_email))


def _add_executive_officer(section: CommitteesSection, name: str, chair_name: str, chair_email: str) -> None:
    section.executive_officers.append(OfficeSummary(name=name, officer_name=chair_name, officer_email=chair_email))


def _add_board_committee(section: CommitteesSection, name: str, chair_name: str, chair_email: str) -> None:
    section.board_committees.append(CommitteeSummary(name=name, chair_name=chair_name, chair_email=chair_email))


def _add_president_committee(section: CommitteesSection, name: str, chair_name: str, chair_email: str) -> None:
    section.president_committees.append(CommitteeSummary(name=name, chair_name=chair_name, chair_email=chair_email))


def _add_additional_officer(section: CommitteesSection, name: str, chair_name: str, chair_email: str) -> None:
    section.additional_officers.append(OfficeSummary(name=name, officer_name=chair_name, officer_email=chair_email))


def _skip_committee(section: CommitteesSection, name: str, chair_name: str, chair_email: str) -> None:
    """What a body under a heading nobody recognises is recorded as: nothing."""


def _name_width_of(table_text: str) -> int | None:
    """How wide this table pads its name column, or None if it carries no heading row."""
    heading = _RE_TABLE_HEADING.search(table_text)
    if heading is None:
        return None
    return len(heading.group("label")) + len(heading.group("gap")) - 2


#: Which list each table in the file fills, keyed by the heading over it, and named so the width
#: its column was written at can be recorded against it. A body is in exactly one table, and
#: which one decides whether it reports to the board or to the President - so a heading spelled a
#: way this does not know is dropped rather than guessed at.
_COMMITTEE_TABLES: Final[Mapping[str, tuple[str, Callable[[CommitteesSection, str, str, str], None]]]] = {
    "Project Management Committees (PMCs)": ("pmcs", _add_pmc),
    "Executive Officers": ("executive_officers", _add_executive_officer),
    "Board Committees": ("board_committees", _add_board_committee),
    # "three Board Committees" heads the table in one 2003 revision, which is the
    # only place the file has ever counted them
    "three Board Committees": ("board_committees", _add_board_committee),
    "President's Committees": ("president_committees", _add_president_committee),
    # the file called them the Officer's Committees until 2011
    "Officer's Committees": ("president_committees", _add_president_committee),
    "additional Officers": ("additional_officers", _add_additional_officer),
    # and headed the additional officers "additional Offices" until 2013 - one
    # table under two names, and reading only the newer one loses the office
    # rather than the spelling
    "additional Offices": ("additional_officers", _add_additional_officer),
}


class CommitteeInfoParser:
    """Parses the committee-info.txt file."""

    def __init__(self, path: pathlib.Path) -> None:
        self._path = path

    @property
    def path(self) -> pathlib.Path:
        return self._path

    @property
    def yaml_path(self) -> pathlib.Path:
        return self.path.parent / f"{self.path.stem}.yaml"

    async def parse_yaml(self) -> CommitteeInfoYaml:
        yaml_file = self.yaml_path
        if yaml_file.exists():
            async with aiofiles.open(yaml_file) as fp:
                content = await fp.read()

                m = _RE_YAML_CONTENT.match(content)
                if m:
                    header = m.group("header")
                    footer = m.group("footer")

                    yaml_data = yaml.safe_load(m.group("yaml") or "")
                    return CommitteeInfoYaml(header=header, footer=footer, data=yaml_data)
                else:
                    _LOGGER.warning("parse_yaml: could not parse file '%s'", yaml_file)

        else:
            _LOGGER.warning("parse_yaml: '%s' does not exist", self.yaml_path)

        return CommitteeInfoYaml()

    async def parse_txt(self) -> CommitteeInfo:
        async with aiofiles.open(self.path, encoding="utf-8", errors="surrogateescape") as fp:
            data = await fp.read()

            _LOGGER.debug("parsing committee-info.txt at '%s'", self._path)

            # Cut with `text_sections`, which keeps a section's indentation, and never left-aligned
            # (`parser_utils.trim_edge`) as an agenda's sections are: committee-info.txt's indentation is
            # layout the file keeps, and none of its patterns anchor at a line start, so trimming a section
            # only rewrites the prose the section opens with (issue #708).
            idx = create_idx(data, _RE_SECTIONS)

            header = get_data_before_section(0, idx, data)

            committees_section = CommitteesSection()
            reporting_section = ReportingSection()
            membership_section = CommitteeMembershipSection()

            for i in range(len(idx)):
                section_number = int(idx[i].group("num"))
                section_name = idx[i].group("name").strip()

                if section_number == 1 and section_name == "APACHE SOFTWARE FOUNDATION COMMITTEES":
                    _LOGGER.debug("found section %s. %s", section_number, section_name)
                    section_text = get_section(i, idx, data)
                    self._parse_committees_section(section_text, committees_section)
                elif section_number == 2:
                    # TODO: need to implement
                    _LOGGER.debug("found section %s. %s", section_number, section_name)
                    section_text = get_section(i, idx, data)
                    self._parse_reporting_section(section_text, reporting_section)
                elif section_number == 3 and section_name == "COMMITTEE MEMBERSHIP AND CHANGE PROCESS":
                    _LOGGER.debug("found section %s. %s", section_number, section_name)
                    section_text = get_section(i, idx, data)
                    self._parse_committee_membership_section(section_text, membership_section)

            return CommitteeInfo(
                header=header, committees=committees_section, reporting=reporting_section, membership=membership_section
            )

    @staticmethod
    def _parse_committees_section(section_text: str, committees_section: CommitteesSection) -> None:
        committees_idx = create_idx(section_text, _RE_COMMITTEES)
        for j in range(len(committees_idx)):
            committees_type = committees_idx[j].group("type").replace("\n", " ").strip()
            committees_text = get_section(j, committees_idx, section_text)

            _LOGGER.debug("found committees type '%s'", committees_type)

            if committees_type == _DIRECTORS:
                CommitteeInfoParser._parse_directors(committees_text, committees_section)
                continue

            table = _COMMITTEE_TABLES.get(committees_type)
            if table is None:
                _LOGGER.warning("encountered unknown committee type '%s', skipping", committees_type)
                table_name, add_committee = "", _skip_committee
            else:
                table_name, add_committee = table

            name_width = _name_width_of(committees_text)
            if table_name and name_width is not None:
                committees_section.name_widths[table_name] = name_width

            committee_idx = create_idx(committees_text, _RE_COMMITTEE)
            for k in range(len(committee_idx)):
                committee_name = committee_idx[k].group("committee").strip()
                chair_name = committee_idx[k].group("chair").strip()
                chair_email = committee_idx[k].group("email").strip()

                _LOGGER.debug("found committee '%s' with chair '%s'", committee_name, chair_name)
                add_committee(committees_section, committee_name, chair_name, chair_email)

            committees_section.footer = get_tail_data(committee_idx, committees_text).rstrip("=\n ")

    @staticmethod
    def _parse_directors(table_text: str, committees_section: CommitteesSection) -> None:
        """Every line from the heading to the first blank one is a row. A row not written `Name (uid)`
        is kept as written rather than dropped, which would read as the director having left."""
        lines = table_text.split("\n")
        start = next((index for index, line in enumerate(lines) if line.strip()), len(lines))
        if lines[start : start + 2] == _DIRECTORS_HEADING:
            start += 2
        end = next((index for index in range(start, len(lines)) if not lines[index].strip()), len(lines))

        committees_section.directors = []
        for index, line in enumerate(lines[start:end]):
            row = _RE_DIRECTOR.fullmatch(line.rstrip())
            if row is None:
                committees_section.unreadable_directors.append((index, line))
            else:
                committees_section.directors.append(DirectorSummary(name=row.group("name"), uid=row.group("uid")))
        committees_section.footer = "\n".join(lines[end:]).strip().rstrip("=\n ")

    @staticmethod
    def _parse_reporting_section(section_text: str, reporting_section: ReportingSection) -> None:
        reporting_idx = create_idx(section_text, _RE_REPORTING_PERIODS)
        for j in range(len(reporting_idx)):
            months_str = str(reporting_idx[j].group("months"))
            reporting_text = get_section(j, reporting_idx, section_text)

            newline_index = reporting_text.find("\n\n")
            if newline_index != -1:
                reporting_text = reporting_text[0 : reporting_text.find("\n\n") + 1]

            cttees = []
            committee_idx = create_idx(reporting_text, _RE_REPORTING_COMMITTEE)
            for k in range(len(committee_idx)):
                committee_name = committee_idx[k].group("committee").strip()
                cttees.append(committee_name)

            reporting_section.reporting_period[months_str] = cttees

        next_month_idx = create_idx(section_text, _RE_REPORTING_NEXT_MONTH)
        for j in range(len(next_month_idx)):
            next_month_text = get_section(j, next_month_idx, section_text)

            reporting_committee_idx = create_idx(next_month_text, _RE_REPORTING_COMMITTEE_NEXT_MONTH)
            for k in range(len(reporting_committee_idx)):
                committee_name = reporting_committee_idx[k].group("committee").strip()
                remark = reporting_committee_idx[k].group("remark")
                reporting_section.next_month.append(Reporting(name=committee_name, remark=remark))

    @staticmethod
    def _parse_committee_membership_section(section_text: str, membership_section: CommitteeMembershipSection) -> None:
        committees_idx = create_idx(section_text, _RE_COMMITTEES_SECTION_3)

        membership_section.header = get_data_before_section(0, committees_idx, section_text)

        for j in range(len(committees_idx)):
            committee_name = committees_idx[j].group("name").strip()
            established = committees_idx[j].group("established").strip()
            remark = committees_idx[j].group("remark")
            committees_text = get_section(j, committees_idx, section_text)

            committee_data = CommitteeMembership(name=committee_name, established=established, remark=remark)
            membership_section.committees.append(committee_data)

            committee_idx = create_idx(committees_text, _RE_COMMITTEE_MEMBER)
            for k in range(len(committee_idx)):
                member_name = committee_idx[k].group("name").strip()
                member_email = committee_idx[k].group("email").strip()
                member_since = committee_idx[k].group("since").strip()
                member_remark = committee_idx[k].group("remark")

                committee_data.members.append(
                    CommitteeMember(name=member_name, email=member_email, added=member_since, remark=member_remark)
                )
            # each row as written from the name to the "[" of its date, which is what says its columns
            leads = [committees_text[row.start("name") : row.start("since") - 1] for row in committee_idx]
            committee_data.columns = MemberColumns.of(committee_data.members, leads)
