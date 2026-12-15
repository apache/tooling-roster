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

import bisect
import logging
from typing import TYPE_CHECKING, Final

import pydantic

from app import slugs

if TYPE_CHECKING:
    from collections.abc import Iterator

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


# The uid is the local part of the address committee-info.txt records. Here rather than in a
# shared module because this file is the only thing that asks: three call sites, all below.
def _uid_from_email(email: str) -> str | None:
    if "@" in email:
        return email[0 : email.find("@")]
    return None


class CommitteeSummary(pydantic.BaseModel):
    name: str
    chair_name: str
    chair_email: str

    @property
    def chair(self) -> str:
        return f"{self.chair_name} <{self.chair_email}>"

    @property
    def chair_uid(self) -> str | None:
        return _uid_from_email(self.chair_email)


class OfficeSummary(pydantic.BaseModel):
    name: str
    officer_name: str
    officer_email: str

    @property
    def officer(self) -> str:
        return f"{self.officer_name} <{self.officer_email}>"

    @property
    def officer_uid(self) -> str | None:
        return _uid_from_email(self.officer_email)


class DirectorSummary(pydantic.BaseModel):
    """One director, written `Name (uid)` at the start of the line. Whimsy reads every indented line of
    section 1 - as a committee and its chair where it has an @apache.org address, and after the
    Executive Officers as an office whether or not it has one - so a row that is not indented and has
    no address is read by none of its scans (`ASF::Committee.parse_committee_info_nocache`)."""

    name: str
    uid: str


class CommitteeMembership(pydantic.BaseModel):
    name: str
    established: str
    remark: str | None = None
    members: list[CommitteeMember] = pydantic.Field(default_factory=list)
    columns: MemberColumns | None = None
    """The columns the file lays this block's rows out in, where they are not the ones BAT writes. Another
    writer may lay a block out its own way while the rest of the file keeps BAT's, so a block is written
    back in its own columns, and one without - a new block, or one BAT wrote - in BAT's."""


class CommitteeMember(pydantic.BaseModel):
    name: str
    email: str
    added: str
    remark: str | None = None

    @property
    def uid(self) -> str | None:
        return _uid_from_email(self.email)


_NAME_FLOOR: Final[int] = 25
_EMAIL_FLOOR: Final[int] = 31
_GAP: Final[int] = 2


class MemberColumns(pydantic.BaseModel):
    """How one section 3 block lays out its rows: each name padded to `name` with `name_gap` spaces after it,
    and each `<address>` to `email` with `email_gap` after it. A row wider than a column widens it for the
    whole block, since the block's writer pads to its longest; a column keeps its width when its widest row
    leaves, and each gap stays what the block had."""

    name: int
    email: int
    name_gap: int
    email_gap: int

    @classmethod
    def of(cls, members: list[CommitteeMember], leads: list[str]) -> MemberColumns | None:
        """The columns `leads` - each member's row as written, from the name up to its date - are laid out
        in. None where they are BAT's own, and where the rows are in no columns of spaces at all: written
        back BAT's way, such a block shows in the round trip rather than being guessed at."""
        if not members or member_leads(members, None) == leads:
            return None
        names, emails = {lead.index("<") for lead in leads}, {len(lead) - lead.index("<") for lead in leads}
        if len(names) != 1 or len(emails) != 1:
            return None
        name, email = names.pop(), emails.pop()
        name_gap = min(name - len(member.name) for member in members)
        email_gap = min(email - len(member.email) - 2 for member in members)
        if min(name_gap, email_gap) < 1:
            return None
        columns = cls(name=name - name_gap, email=email - email_gap, name_gap=name_gap, email_gap=email_gap)
        # a row the columns do not give back - a tab between them, say - is not in these columns after all
        return columns if member_leads(members, columns) == leads else None


def member_leads(members: list[CommitteeMember], columns: MemberColumns | None) -> list[str]:
    """Each member's row up to its date: the name and the `<address>`, each padded to its column.

    Without columns of its own, BAT's: names to at least 25 and the bare address to at least 31, two
    spaces after each. That pads `<address>` to the width of the bare one, so an address over 29
    characters sets its date two further along than the rest - which is what the file has from it."""
    names = [member.name for member in members]
    fields = [f"<{member.email}>" for member in members]
    if columns is None:
        name = max([_NAME_FLOOR, *map(len, names)])
        email = max([_EMAIL_FLOOR, *(len(member.email) for member in members)])
        name_gap = email_gap = _GAP
    else:
        name = max([columns.name, *map(len, names)])
        email = max([columns.email, *map(len, fields)])
        name_gap, email_gap = columns.name_gap, columns.email_gap
    return [f"{n:<{name}}{' ' * name_gap}{f:<{email}}{' ' * email_gap}" for n, f in zip(names, fields, strict=True)]


class CommitteesSection(pydantic.BaseModel):
    pmcs: list[CommitteeSummary] = pydantic.Field(default_factory=list)
    board_committees: list[CommitteeSummary] = pydantic.Field(default_factory=list)
    president_committees: list[CommitteeSummary] = pydantic.Field(default_factory=list)
    executive_officers: list[OfficeSummary] = pydantic.Field(default_factory=list)
    additional_officers: list[OfficeSummary] = pydantic.Field(default_factory=list)
    directors: list[DirectorSummary] | None = None
    """The directors table, or None where the file has none."""
    unreadable_directors: list[tuple[int, str]] = pydantic.Field(default_factory=list)
    """Rows of the directors table not written `Name (uid)`, as they stand and where: a director dropped from
    the reading, which the roster refuses to read rather than unseat them."""
    footer: str = ""
    name_widths: dict[str, int] = pydantic.Field(default_factory=dict)
    """How wide each table's name column was in the file, keyed by the attribute holding that
    table. The file pads names to a width of its own and lets one longer than that overflow -
    "Infrastructure Administrator" runs past the column its table keeps - so a width recomputed
    from the longest name reflows tables the change never touched (issue #708). A table the file
    did not have has no entry here, and is written at the width the writer has always used."""

    def change_officer(self, office_name: str, officer_name: str, officer_email: str) -> bool:
        """
        Set the holder of the named executive or additional office or board committee or presidents committee.
        Returns True if found.

        FIXME: this method is deliberately lenient in the sense that it tries to change the officer for any
               office or committee that matches the name as currently there is no clear distinction between
               an office and committee and things are mixed up. Once that is resolved make explicit
               change_chair and change_officer methods.
        """
        held = self._held(office_name)
        if isinstance(held, OfficeSummary):
            held.officer_name = officer_name
            held.officer_email = officer_email
        elif held is not None:
            held.chair_name = officer_name
            held.chair_email = officer_email
        return held is not None

    def can_change_officer(self, office_name: str) -> bool:
        """Whether `change_officer` would find the office, read as leniently as it reads."""
        return self._held(office_name) is not None

    def _held(self, office_name: str) -> OfficeSummary | CommitteeSummary | None:
        """The office or committee `office_name` names: one of that very name, or else the only one under
        the same id - a resolution's "Assistant VP Legal Affairs" for the file's "Assistant V.P. Legal
        Affairs", which aliases.yaml makes one office. The id is the one the record files an appointment
        under (`slugs.slugify_committee`), so what this writes and what the record says agree. None where
        nothing does, or more than one does."""
        held: list[OfficeSummary | CommitteeSummary] = [
            *self.executive_officers,
            *self.additional_officers,
            *self.board_committees,
            *self.president_committees,
        ]
        exact = [office for office in held if office.name == office_name]
        if exact:
            return exact[0]
        same = slugs.slugify_committee(office_name)
        loose = [office for office in held if slugs.slugify_committee(office.name) == same]
        return loose[0] if len(loose) == 1 else None

    def can_add_office(self, office_name: str) -> bool:
        """Whether `add_office` would add the office: no executive or additional office has its name, or its
        id - a second row for an office the file already writes another way is two offices of one id."""
        same = slugs.slugify_committee(office_name)
        offices = [*self.executive_officers, *self.additional_officers]
        return all(office.name != office_name and slugs.slugify_committee(office.name) != same for office in offices)

    def can_remove_office(self, office_name: str) -> bool:
        """Whether `remove_office` would find the office among the additional offices."""
        return any(office.name == office_name for office in self.additional_officers)

    def seat_director(self, uid: str | None, name: str | None, replacing: str | None) -> bool:
        """The directors table, where the file has one: `replacing` off it, and `uid` on. Returns True
        if it changed. A file with no table is not given one, and nothing is seated without a uid."""
        if self.directors is None or uid is None:
            return False
        remaining = [director for director in self.directors if director.uid != replacing]
        changed = len(remaining) != len(self.directors)
        if all(director.uid != uid for director in remaining):
            remaining.append(DirectorSummary(name=name or uid, uid=uid))
            changed = True
        self.directors = remaining
        return changed

    def add_office(self, office_name: str, officer_name: str, officer_email: str) -> bool:
        """Add an additional office (e.g. a corporate VP). Returns True if added, False if it exists."""
        for office in [*self.executive_officers, *self.additional_officers]:
            if office.name == office_name:
                _LOGGER.warning("ci_txt: office '%s' already exists while trying to add it", office_name)
                return False

        self.additional_officers.append(
            OfficeSummary(name=office_name, officer_name=officer_name, officer_email=officer_email)
        )
        return True

    def remove_office(self, office_name: str) -> bool:
        """Remove an additional office. Returns True if found and removed."""
        for i, office in enumerate(self.additional_officers):
            if office.name == office_name:
                self.additional_officers.pop(i)
                return True
        return False

    @property
    def all_committees(self) -> Iterator[CommitteeSummary]:
        yield from self.pmcs
        yield from self.board_committees
        yield from self.president_committees

    def add_pmc(self, pmc: CommitteeSummary) -> None:
        # first check if the pmc already exists
        for cttee in self.pmcs:
            if cttee.name == pmc.name:
                _LOGGER.warning("ci_txt: pmc with name '%s' already exists while trying to add it", pmc.name)
                return

        # if it does not exist, add it keeping the existing sort order
        bisect.insort(self.pmcs, pmc, key=lambda x: x.name)

    def remove_pmc(self, name: str) -> bool:
        index_to_remove = None
        for i, cttee in enumerate(self.pmcs):
            if cttee.name == name:
                index_to_remove = i
                break

        if index_to_remove is not None:
            self.pmcs.pop(index_to_remove)
            return True
        else:
            return False

    def rename_pmc(self, name: str, new_name: str) -> bool:
        """Give a PMC a new name, keeping its chair. Returns True if it was there to rename.

        Removed and re-inserted rather than renamed in place: the table is held in name order and
        written back in the order it is held, so renaming Isis to Causeway in place would leave
        the row between Impala and Jackrabbit and reflow every line of the file after it.
        """
        for i, cttee in enumerate(self.pmcs):
            if cttee.name == name:
                renamed = self.pmcs.pop(i)
                renamed.name = new_name
                bisect.insort(self.pmcs, renamed, key=lambda x: x.name)
                return True

        return False


class Reporting(pydantic.BaseModel):
    name: str
    remark: str | None = None


class ReportingSection(pydantic.BaseModel):
    reporting_period: dict[str, list[str]] = pydantic.Field(default_factory=dict)
    next_month: list[Reporting] = pydantic.Field(default_factory=list)

    def add_pmc_to_periods(self, name: str) -> None:
        if not self.reporting_period:
            # a file without section 2 has no period to put it in: BAT's own schedule places it
            # (`app.actions.reporting_schedule.follow`), and min() over nothing would raise
            return

        # first check if the pmc already is included
        for _, cttees in self.reporting_period.items():
            if name in cttees:
                _LOGGER.warning("ci_txt: pmc with name '%s' already is within reporting periods", name)
                return

        # pick the period with the least number of reports
        periods_by_number_of_reports = {k: len(v) for k, v in self.reporting_period.items()}
        period = min(periods_by_number_of_reports, key=lambda x: periods_by_number_of_reports[x])

        cttees = self.reporting_period[period]
        bisect.insort(cttees, name)

    def remove_pmc_from_periods(self, name: str) -> None:
        for _, cttees in self.reporting_period.items():
            index_to_remove = None
            for i, cttee in enumerate(cttees):
                if cttee == name:
                    index_to_remove = i
                    break

            if index_to_remove is not None:
                cttees.pop(index_to_remove)

    def rename_pmc_in_periods(self, name: str, new_name: str) -> bool:
        """Rename a PMC where it reports, in the place it already occupies.

        Not remove-then-add: `add_pmc_to_periods` puts a committee in whichever period carries the
        fewest reports, which for a rename would move the project's reporting month. A project
        that renamed itself still reports when it always did.

        Not re-sorted either, unlike the two tables that are genuinely held in name order. These
        lists are the file's own and are not sorted in every file BAT reads - the one under
        `tests/data` opens "RuginePQ, Cheverel, Coronach" - so there is no position to insert at,
        and the entry has not moved: only its name has changed.
        """
        for cttees in self.reporting_period.values():
            for i, cttee in enumerate(cttees):
                if cttee == name:
                    cttees[i] = new_name
                    return True

        return False


class CommitteeMembershipSection(pydantic.BaseModel):
    header: str = ""
    committees: list[CommitteeMembership] = pydantic.Field(default_factory=list)

    def add_pmc(self, pmc: CommitteeMembership) -> None:
        # first check if the pmc already exists
        for cttee in self.committees:
            if cttee.name == pmc.name:
                _LOGGER.warning("ci_txt: pmc with name '%s' already exists while trying to add it", pmc.name)
                return

        # if it does not exist, add it keeping the existing sort order
        bisect.insort(self.committees, pmc, key=lambda x: x.name)

    def remove_pmc(self, name: str) -> bool:
        index_to_remove = None
        for i, cttee in enumerate(self.committees):
            if cttee.name == name:
                index_to_remove = i
                break

        if index_to_remove is not None:
            self.committees.pop(index_to_remove)
            return True
        else:
            return False

    def add_members(self, name: str, members: list[CommitteeMember]) -> list[str] | None:
        """Put people on a PMC's roster, and say whose names were added, or None for no such roster.

        For a merge: the resolution names the members of the ending PMC who join the one taking
        the works over, and this is the roster they join. Somebody already there is skipped rather
        than listed twice - the Flume resolution named four, and a PMC being merged into is where
        an overlap is likeliest.

        None and the empty list are different answers, and the caller acts on the difference: an
        empty list is everybody being on the roster already, which is nothing to do, and None is a
        roster this file does not have, which is the resolution left half carried out.
        """
        for cttee in self.committees:
            if cttee.name != name:
                continue
            # Matched on the committer id rather than the whole address: the id is the person, and
            # the address is where the file happens to have written them. A resolution names them
            # as `uid@apache.org`, and a roster carrying any other address for the same id would
            # otherwise gain them a second time under a second spelling.
            already = {member.uid for member in cttee.members if member.uid is not None}
            added = [member for member in members if member.uid is None or member.uid not in already]
            for member in added:
                bisect.insort(cttee.members, member, key=lambda x: x.name)
            return [member.name for member in added]

        _LOGGER.warning("ci_txt: no roster for pmc '%s' while adding members to it", name)
        return None

    def rename_pmc(self, name: str, new_name: str) -> bool:
        """Give a PMC's roster a new name, keeping its members and its established date.

        Re-inserted for the same reason as `CommitteesSection.rename_pmc`: this section is held
        and written in name order.
        """
        for i, cttee in enumerate(self.committees):
            if cttee.name == name:
                renamed = self.committees.pop(i)
                renamed.name = new_name
                bisect.insort(self.committees, renamed, key=lambda x: x.name)
                return True

        return False
