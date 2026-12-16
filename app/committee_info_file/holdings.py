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

"""What the secretary's apply asks of the roster before it carries a resolution out: whether the
committee, office or PMC roster the change acts on is there, who on a PMC has a name, and whether an id
is taken.

While committee-info.txt and .yaml are of record the files answer (`FileHoldings`), and the apply then
writes them. Once the roster is (`roster.of_record`) the record answers (`app.roster.trial`), and the
apply writes nothing: the roster carries the change out from the record the apply publishes.
"""

from __future__ import annotations

import dataclasses
from typing import Protocol

from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml
from app.committee_info_file.sections import CommitteeMembershipSection, CommitteesSection, ReportingSection


def _empty_text() -> CommitteeInfo:
    return CommitteeInfo(
        header="", committees=CommitteesSection(), reporting=ReportingSection(), membership=CommitteeMembershipSection()
    )


class Holdings(Protocol):
    def has_committee(self, name: str) -> bool:
        """Whether a PMC, a board committee or a President's committee has this name."""
        ...

    def has_pmc(self, name: str) -> bool: ...

    def has_pmc_roster(self, name: str) -> bool:
        """Whether there is a roster of PMC members by this name to add people to."""
        ...

    def pmc_members(self, name: str) -> list[tuple[str | None, str]]:
        """`(uid, name as written)` for each member on the roster of the PMC with this name."""
        ...

    def can_change_officer(self, office_name: str) -> bool:
        """Whether an office, a board committee or a President's committee has this name."""
        ...

    def can_add_office(self, office_name: str) -> bool:
        """Whether no executive or additional office has this name."""
        ...

    def can_remove_office(self, office_name: str) -> bool:
        """Whether an additional office has this name."""
        ...

    def has_id(self, committee_id: str) -> bool:
        """Whether a committee, current or ended, is kept under this id."""
        ...


@dataclasses.dataclass
class FileHoldings:
    """The files, as the apply has parsed them and goes on to write them."""

    ci_text: CommitteeInfo = dataclasses.field(default_factory=_empty_text)
    ci_yaml: CommitteeInfoYaml = dataclasses.field(default_factory=CommitteeInfoYaml)
    """Either file alone answers what it holds, and the other then holds nothing: a write to one asks
    only that one."""

    def has_committee(self, name: str) -> bool:
        return any(cttee.name == name for cttee in self.ci_text.committees.all_committees)

    def has_pmc(self, name: str) -> bool:
        return any(cttee.name == name for cttee in self.ci_text.committees.pmcs)

    def has_pmc_roster(self, name: str) -> bool:
        return any(roster.name == name for roster in self.ci_text.membership.committees)

    def pmc_members(self, name: str) -> list[tuple[str | None, str]]:
        return [
            (member.uid, member.name)
            for roster in self.ci_text.membership.committees
            if roster.name == name
            for member in roster.members
        ]

    def can_change_officer(self, office_name: str) -> bool:
        return self.ci_text.committees.can_change_officer(office_name)

    def can_add_office(self, office_name: str) -> bool:
        return self.ci_text.committees.can_add_office(office_name)

    def can_remove_office(self, office_name: str) -> bool:
        return self.ci_text.committees.can_remove_office(office_name)

    def has_id(self, committee_id: str) -> bool:
        return self.ci_yaml.find_committee_info_by_id(committee_id) is not None
