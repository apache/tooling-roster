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

from typing import Any

import pydantic

from app.committee_info_file.sections import (  # noqa: TC001 - pydantic reads the annotations at runtime
    CommitteeMembershipSection,
    CommitteesSection,
    ReportingSection,
)


class CommitteeInfo(pydantic.BaseModel):
    header: str
    committees: CommitteesSection
    reporting: ReportingSection
    membership: CommitteeMembershipSection

    def remove_pmc(self, name: str) -> None:
        self.committees.remove_pmc(name)
        self.reporting.remove_pmc_from_periods(name)
        self.membership.remove_pmc(name)

    def change_officer(self, office_name: str, officer_name: str, officer_email: str) -> bool:
        """Record a new holder for the named executive or additional office."""
        return self.committees.change_officer(office_name, officer_name, officer_email)

    def add_office(self, office_name: str, officer_name: str, officer_email: str) -> bool:
        """Add an additional office (e.g. a corporate VP) with its initial holder."""
        return self.committees.add_office(office_name, officer_name, officer_email)

    def remove_office(self, office_name: str) -> bool:
        """Remove an additional office."""
        return self.committees.remove_office(office_name)

    def rename_pmc(self, name: str, new_name: str) -> bool:
        """Rename a PMC in all three sections. True if the table of committees had it.

        The table decides. It is what the rest of the file is keyed on, so a committee missing
        from it is not a committee to rename - and the roster and the reporting schedule are only
        touched once it has been, rather than half-renaming the file and reporting failure.

        Those two are still allowed to have nothing: a roster or a reporting slot that was already
        missing does not make the rename a failure, because the table is what the answer is about.
        """
        if not self.committees.rename_pmc(name, new_name):
            return False

        self.reporting.rename_pmc_in_periods(name, new_name)
        self.membership.rename_pmc(name, new_name)
        return True


class CommitteeInfoYaml(pydantic.BaseModel):
    header: str | None = None
    footer: str | None = None
    data: dict[str, Any] = pydantic.Field(default_factory=dict)

    def find_committee_info_by_id(self, cttee_id: str) -> dict[str, Any] | None:
        for key in (":cttees", ":tlps"):
            d = self.data.get(key, {})
            if cttee_id in d:
                return d[cttee_id]

        return None

    def previous_names(self) -> list[tuple[str, str, str]]:
        """What each body was called before, as `(id, the name now, the name then)`.

        `:previous_name:` is where the Foundation records a rename, and it is the half of a
        rename that no reading of the minutes supplies: the resolution is titled "Change the
        Apache Isis Project Name" and the new name is in its body, so the two halves of that
        project's history join here or nowhere.

        A body with no `:name:` is skipped rather than guessed at. The id is committee-info.yaml's
        own and is not always what a name slugifies to - `climate` is `openclimateworkbench` here
        - so without the current name there is nothing to point the old one at.
        """
        renamed = []
        for key in (":cttees", ":tlps"):
            section = self.data.get(key)
            # A section that is there but is not a mapping - a list, a string - has no items to
            # walk. Skipped the way a malformed entry below is, rather than raising: the file is
            # upstream, and a reload that fails takes the whole roster with it.
            if not isinstance(section, dict):
                continue
            for cttee_id, info in section.items():
                if not isinstance(info, dict):
                    continue
                previous, current = info.get(":previous_name"), info.get(":name")
                if previous and current:
                    renamed.append((cttee_id, str(current), str(previous)))

        return renamed

    def add_pmc(self, cttee_id: str, name: str, established_date: str, description: str, site: str) -> None:
        tlps = self.data.setdefault(":tlps", {})

        tlps[cttee_id] = {
            ":name": name,
            ":description": description,
            ":site": site,
            ":established": "-".join(established_date.split("-")[0:2]),
            ":established_date": established_date,
        }

    def remove_pmc(self, cttee_id: str) -> bool:
        for key in (":cttees", ":tlps"):
            d = self.data.get(key, {})
            if cttee_id in d:
                d.pop(cttee_id)
                return True

        return False

    def retire_pmc(self, cttee_id: str, retired: str, retired_date: str, merged_into: str | None = None) -> bool:
        """Record that a committee has ended, and where its works went if not to the Attic.

        `merged_into` is the id of the PMC taking them over - the key of another entry in this same
        file rather than a display name, since following it is the whole point of writing it down.
        Every termination settles this question: 99 of the 111 in the record hand the works to the
        Attic, which is what no `:merged_into:` means, and two name a PMC.

        Without a field the answer went into `:comment:`, by hand and read by nothing - "joined
        Logging Services in Nov 2023" is still the only record of what became of Flume.
        """
        for key in (":cttees", ":tlps"):
            d = self.data.get(key, {})
            if cttee_id in d:
                cttee = d.get(cttee_id)
                cttee[":retired"] = retired
                cttee[":retired_date"] = retired_date
                if merged_into is not None:
                    cttee[":merged_into"] = merged_into
                return True

        return False

    def record_merge(self, cttee_id: str, into_id: str) -> bool:
        """Say where an already-retired committee's works went, or False for no such entry.

        `retire_pmc` writes this at the moment the board decides it. This one is for a committee
        the file already carries as retired, which is the two the record settled before there was
        a field to put the answer in - `scripts/backfill-merged-into.py` is its only caller.
        """
        for key in (":cttees", ":tlps"):
            d = self.data.get(key, {})
            if cttee_id in d:
                d[cttee_id][":merged_into"] = into_id
                return True

        return False

    def rename_pmc(self, cttee_id: str, new_cttee_id: str, new_name: str, site: str) -> bool:
        """Move a committee's entry to its new id, recording what it used to be called.

        The file keys a committee by its id, so a rename moves the entry rather than editing it -
        `causeway:` carries Isis's establishment date and a `:previous_name: Isis`, and there is
        no `isis:` left. The name it used to go by is taken from the entry itself rather than
        from the resolution, because that is how the file spelt it.
        """
        for key in (":cttees", ":tlps"):
            d = self.data.get(key, {})
            if cttee_id not in d:
                continue
            if new_cttee_id != cttee_id and self.find_committee_info_by_id(new_cttee_id) is not None:
                # the new id is another committee's; moving onto it would delete that one.
                # `RenameCommittee` asks the same question before calling, because it has to tell
                # this apart from the file simply not having the committee - this is the guard for
                # anything else that reaches here.
                return False

            if new_cttee_id == cttee_id and d[cttee_id].get(":name") == new_name:
                # The entry is already the renamed one. That happens when aliases.yaml has folded
                # the pair, which makes both names slugify to the new id - so the move addresses
                # the entry it is standing on. Rewriting it would take `:previous_name` from the
                # `:name` here, which is the new name, and write over the name the project had.
                # The two ids can also be equal for a rename that only respaces a name, and that
                # one does have something to write, so the name decides rather than the id alone.
                return True

            cttee = d.pop(cttee_id)
            cttee[":previous_name"] = cttee.get(":name", cttee_id)
            cttee[":name"] = new_name
            cttee[":site"] = site
            d[new_cttee_id] = cttee
            return True

        return False

    def __len__(self) -> int:
        num_cttees = 0
        for key in (":cttees", ":tlps"):
            num_cttees += len(self.data.get(key, {}))
        return num_cttees
