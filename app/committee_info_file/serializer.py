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

import collections
from io import StringIO
from typing import TYPE_CHECKING, TextIO

import yaml

from app.committee_info_file.sections import (
    CommitteeMembership,
    CommitteesSection,
    CommitteeSummary,
    OfficeSummary,
    member_leads,
)
from app.indentation import IndentationWriter

if TYPE_CHECKING:
    from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml


def unread_lines(text: str, written: str) -> list[str]:
    """The lines of `text` that `written` - what a reader made of it, written back - leaves out, as `text`
    has them.

    Every writer of committee-info replaces the whole file with what it read of it, so a line it did not
    read is a line its commit takes out: somebody else's edit, made in svn, reverted without a word.
    Compared by the words on each line, and how often each line occurs: a line written back re-padded or
    in another place was still read, and a blank one says nothing.
    """
    kept = collections.Counter(tuple(line.split()) for line in written.splitlines())
    unread = []
    for line in text.splitlines():
        words = tuple(line.split())
        if not words:
            continue
        if kept[words]:
            kept[words] -= 1
        else:
            unread.append(line)
    return unread


def unread_in_txt(text: str, ci_text: CommitteeInfo) -> list[str]:
    """`unread_lines` of committee-info.txt and `ci_text`, the parser's reading of it - written back with
    section 2 where the file has one, since a writer leaving it out does so on purpose."""
    output = StringIO()
    CommitteeInfoSerializer(ci_text, with_reporting=bool(ci_text.reporting.reporting_period)).serialize(output)
    return unread_lines(text, output.getvalue())


def unread_in_yaml(text: str, ci_yaml: CommitteeInfoYaml) -> list[str]:
    """`unread_lines` of committee-info.yaml and `ci_yaml`, the parser's reading of it, written back: the
    data and the header and footer are kept, so what it leaves out is a comment inside a section."""
    output = StringIO()
    CommitteeInfoYamlSerializer(ci_yaml).serialize(output)
    return unread_lines(text, output.getvalue())


class CommitteeInfoYamlSerializer:
    def __init__(self, ci_yaml: CommitteeInfoYaml) -> None:
        self._ci_yaml = ci_yaml

    @property
    def ci_yaml(self) -> CommitteeInfoYaml:
        return self._ci_yaml

    def serialize(self, output: TextIO) -> None:
        with IndentationWriter(output) as writer:
            if self.ci_yaml.header:
                writer.writeln(self.ci_yaml.header)
            yaml.dump(self.ci_yaml.data, output, width=100)
            if self.ci_yaml.footer:
                writer.write(self.ci_yaml.footer)


class CommitteeInfoSerializer:
    def __init__(self, ci_text: CommitteeInfo, *, with_reporting: bool = True):
        """`with_reporting` is whether the file still carries section 2, the reporting schedule and the
        next-month list. Without it, section 3 keeps its number: the parser finds a section by it, and so
        may every other reader of the file."""
        self._ci_text = ci_text
        self._with_reporting = with_reporting

    @property
    def ci_text(self) -> CommitteeInfo:
        return self._ci_text

    def serialize(self, output: TextIO) -> None:
        with IndentationWriter(output) as writer:
            writer.writeln(self.ci_text.header)

            self.write_committees_section(writer)
            if self._with_reporting:
                self.write_reporting_section(writer)
            self.write_membership_section(writer)

    def write_committees_section(self, writer: IndentationWriter) -> None:
        writer.writeln()
        writer.writeln("1. APACHE SOFTWARE FOUNDATION COMMITTEES")
        writer.writeln()

        section = self.ci_text.committees

        self.write_committees(
            writer,
            "The Apache Software Foundation has the following Project Management\nCommittees (PMCs):",
            section.pmcs,
            section.name_widths.get("pmcs"),
        )
        self.write_committees(
            writer,
            "The ASF also has the following Board Committees:",
            section.board_committees,
            section.name_widths.get("board_committees"),
        )
        self.write_committees(
            writer,
            "The ASF also has the following President's Committees:",
            section.president_committees,
            section.name_widths.get("president_committees"),
        )

        self.write_offices(
            writer,
            "The ASF also has the following Executive Officers:",
            section.executive_officers,
            section.name_widths.get("executive_officers"),
        )
        self.write_offices(
            writer,
            "The ASF also has the following additional Officers:",
            section.additional_officers,
            section.name_widths.get("additional_officers"),
        )
        self.write_directors(writer, section)

        if section.footer:
            writer.writeln()
            writer.writeln(section.footer)
            writer.writeln()
            writer.writeln()

        self.write_end_section(writer)

    def write_end_section(self, writer: IndentationWriter) -> None:
        writer.writeln("=============================================================================")

    def write_committees(
        self,
        writer: IndentationWriter,
        header: str,
        committees: list[CommitteeSummary],
        name_width: int | None = None,
    ) -> None:
        if len(committees) > 0:
            writer.writeln()
            writer.writeln(header)
            writer.writeln()

            writer.level_up(4)
            writer.write()

            longest_name = _column_width(name_width, 22, [x.name for x in committees])

            writer.writeln(f"{'NAME      ':<{longest_name}}  CHAIR")
            writer.writeln(f"{'----------':<{longest_name}}  ---------------")

            for committee in committees:
                writer.writeln(f"{committee.name:<{longest_name}}  {committee.chair}")

            writer.level_down()
            writer.writeln()

    def write_offices(
        self, writer: IndentationWriter, header: str, offices: list[OfficeSummary], name_width: int | None = None
    ) -> None:
        if len(offices) > 0:
            writer.writeln()
            writer.writeln(header)
            writer.writeln()

            writer.level_up(4)
            writer.write()

            longest_name = _column_width(name_width, 28, [x.name for x in offices])

            writer.writeln(f"{'Office    ':<{longest_name}}  Officer")
            writer.writeln(f"{'----------':<{longest_name}}  ---------------")

            for office in offices:
                writer.writeln(f"{office.name:<{longest_name}}  {office.officer}")

            writer.level_down()
            writer.writeln()

    def write_directors(self, writer: IndentationWriter, section: CommitteesSection) -> None:
        """Unindented, with no address on a row, which keeps every one of Whimsy's section 1 scans out of
        it (`DirectorSummary`). A row the parser could not read goes back where it was, as written:
        dropped, the next commit of the file would unseat that director without a word."""
        if section.directors is None:
            return
        rows = [f"{director.name} ({director.uid})" for director in section.directors]
        for index, line in section.unreadable_directors:
            rows.insert(index, line)
        writer.writeln()
        writer.writeln("The ASF also has the following Directors:")
        writer.writeln()
        for line in ("NAME", "----------", *rows):
            writer.writeln(line)
        writer.writeln()

    def write_reporting_section(self, writer: IndentationWriter) -> None:
        writer.writeln()
        writer.writeln("2. REPORTING PROCESS AND SCHEDULE")
        writer.writeln()
        writer.writeln()
        writer.writeln("The assigned quarterly reporting periods are:")

        section = self.ci_text.reporting
        for period, cttees in section.reporting_period.items():
            writer.writeln()
            writer.writeln()
            writer.writeln(period)
            writer.writeln(f"{'-' * len(period)}")
            writer.level_up(4)
            for cttee in cttees:
                writer.writeln(cttee)
            writer.level_down()

        writer.writeln()
        writer.writeln()
        writer.writeln("""The following lists those projects who need to report at the next meeting,
along with a comment as to how long this is expected to be the case. No comment
implies that they are expected to report every month.""")

        writer.writeln()
        writer.writeln("Next month")
        writer.writeln("----------")
        writer.level_up(4)
        for reporting in section.next_month:
            if reporting.remark is None:
                writer.writeln(reporting.name)
            else:
                writer.writeln(f"{reporting.name:<{22}} # {reporting.remark}")

        writer.level_down()

        writer.writeln()
        writer.writeln()
        self.write_end_section(writer)

    def write_membership_section(self, writer: IndentationWriter) -> None:
        writer.writeln()
        writer.writeln("3. COMMITTEE MEMBERSHIP AND CHANGE PROCESS")
        writer.writeln()
        writer.writeln()

        section = self.ci_text.membership

        writer.writeln(section.header)
        writer.writeln()
        writer.writeln()

        for committee in section.committees:
            self.write_committee(writer, committee)

        writer.writeln()

        self.write_end_section(writer)

    def write_committee(self, writer: IndentationWriter, committee: CommitteeMembership) -> None:
        writer.writeln()
        writer.write(f"* {committee.name}  ({committee.established})")
        if committee.remark:
            writer.write(f" {committee.remark}")
        writer.writeln()
        writer.level_up(4)

        for member, lead in zip(committee.members, member_leads(committee.members, committee.columns), strict=True):
            writer.write(f"{lead}[{member.added}]")
            if member.remark is not None:
                writer.write(f" {member.remark}")
            writer.writeln()

        writer.level_down()
        writer.writeln()


def _column_width(name_width: int | None, floor: int, names: list[str]) -> int:
    """How wide to pad the name column: what the file used, or what it has always defaulted to.

    A table the file did not carry has no recorded width - a new one, or a section rebuilt from
    nothing - and only then is the width taken from the longest name in it."""
    if name_width is not None:
        return name_width
    return max(floor, _get_max_length(names))


def _get_max_length(data: list[str]) -> int:
    if len(data) == 0:
        return 0
    else:
        return len(max(data, key=len))
