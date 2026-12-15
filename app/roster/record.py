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

"""The roster record: one document per body, and an index beside them.

What is here is facts and nothing else - a person is a uid, a date is ISO, a body is an id. How
committee-info.txt lays those facts out, and what name it writes beside a uid, is the renderer's
(`app.roster.layout`), which is what lets the record be read by something that has never seen the
file. See docs/roster-service.md, and schema/roster-1.4.json for the strict form of the same shape.

Besides, the one rule that reads a body's facts alone: where its mail goes (`mail_lists`), which the
roster's notices and invitations write to and `GET /api/roster/bodies` gives the rest of BAT.
"""

from __future__ import annotations

import datetime
import enum
import logging
import re
from typing import TYPE_CHECKING, Annotated, Final

import pydantic

if TYPE_CHECKING:
    from collections.abc import Mapping

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

SCHEMA_MAJOR: Final[int] = 1
SCHEMA_MINOR: Final[int] = 4

BOARD: Final[str] = "board"
"""The id of the Board of Directors, the one body of `Kind.BOARD`."""
BOARD_NAME: Final[str] = "Board of Directors"

VACANT: Final[str] = "notinavail"
"""The uid a chair or an office nobody holds is written with, as `User.is_vacant_user` reads it."""

BEFORE_TRACKING: Final[str] = "before-tracking"
"""A membership that predates the tracking of it - reporter's `0`, said rather than dated as 1970."""


def _a_real_day(value: str) -> str:
    """The pattern says the shape; this says it is a day the calendar has - not 2026-13-45."""
    datetime.date.fromisoformat(value if len(value) == 10 else f"{value}-01")
    return value


def _joined(value: str) -> str:
    return value if value == BEFORE_TRACKING else _a_real_day(value)


Id = Annotated[str, pydantic.StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]*$")]
"""A body's id, as schema/roster-1.4.json has it. The model holds the strict schema's rules and is
the stricter of the two - the schema allows a `reporting` key BAT does not write - so a document the
model accepts the schema accepts: tests/roster/test_roster_service.py checks they agree."""
Uid = Annotated[str, pydantic.StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]*$")]
Name = Annotated[str, pydantic.StringConstraints(min_length=1)]
DAY_PATTERN: Final[str] = r"^\d{4}-\d{2}-\d{2}$"
DAY_OR_MONTH_PATTERN: Final[str] = r"^\d{4}-\d{2}(-\d{2})?$"
Day = Annotated[str, pydantic.StringConstraints(pattern=DAY_PATTERN), pydantic.AfterValidator(_a_real_day)]
DayOrMonth = Annotated[
    str, pydantic.StringConstraints(pattern=DAY_OR_MONTH_PATTERN), pydantic.AfterValidator(_a_real_day)
]
Joined = Annotated[
    str,
    pydantic.StringConstraints(pattern=r"^(\d{4}-\d{2}-\d{2}|before-tracking)$"),
    pydantic.AfterValidator(_joined),
]


class Kind(enum.StrEnum):
    PMC = "pmc"
    BOARD_COMMITTEE = "board-committee"
    PRESIDENTS_COMMITTEE = "presidents-committee"
    EXECUTIVE_OFFICE = "executive-office"
    ADDITIONAL_OFFICE = "additional-office"
    BOARD = "board"
    """The Board of Directors, its directors on `pmc`. Since 1.1."""

    @property
    def is_office(self) -> bool:
        return self in (Kind.EXECUTIVE_OFFICE, Kind.ADDITIONAL_OFFICE)


class What(enum.StrEnum):
    """What changed in a body, as the roster's change log (`app.roster.change_feed`) says it. Here, beside
    `Kind`, so that a reader of the log can name a change without importing the module that writes it."""

    ESTABLISHED = "established"
    ENDED = "ended"
    """`detail` is the body it was merged into, for a merge. Empty where no target is known: a retirement to
    the Attic, a resolution that names none, or a target the roster does not hold - and for a PMC that
    became an office."""
    RENAMED = "renamed"
    """`detail` is the id it had."""
    CHAIR = "chair"
    HOLDER = "holder"
    JOINED = "joined"
    """As a member: of a PMC or a committee, or a director on the board."""
    LEFT = "left"
    COMMITTER_JOINED = "committer-joined"
    COMMITTER_LEFT = "committer-left"


class _Strict(pydantic.BaseModel):
    model_config = pydantic.ConfigDict(extra="forbid", validate_assignment=True)


class Schema(_Strict):
    major: int = SCHEMA_MAJOR
    minor: int = SCHEMA_MINOR


class Membership(_Strict):
    """One person on a PMC, or committing to its project, from `joined` until `left`."""

    uid: Uid
    joined: Joined | None = None
    """`YYYY-MM-DD`, or `before-tracking`. None where nothing records when - which committee-info.txt
    never does for a committer, since it has none."""
    left: Day | None = None
    """Absent while they are still on it. The day they left, where the write that took them off said
    so; a departure inferred from two snapshots has no day, and is not given one."""

    @property
    def current(self) -> bool:
        return self.left is None


class Former(_Strict):
    """What a renamed body was called, and the day it stopped being called that."""

    id: Id
    name: Name
    until: Day | None = None
    """The rename's date. None where the record does not date it: `:previous_name:` never did."""


class Body(_Strict):
    """A committee, or an office. One document each, current or ended."""

    schema_: Schema = pydantic.Field(default_factory=Schema, alias="schema")
    id: Id
    kind: Kind
    name: Name
    chair: Uid | None = None
    """The chair's uid, for a committee. None where the file names nobody, or nobody with an account."""
    holder: Uid | None = None
    """The holder's uid, for an office."""
    established: DayOrMonth | None = None
    """`YYYY-MM-DD`, or `YYYY-MM` where only the month is known."""
    retired: DayOrMonth | None = None
    merged_into: Id | None = None
    """The body that took the works on, for a merge. Absent for a retirement to the Attic."""
    office_since: DayOrMonth | None = None
    """The day a committee became the office it is now: the board ended the one and created the other
    under one id. `established` stays the committee's. Since 1.2."""
    site: str | None = None
    mail: Annotated[str, pydantic.StringConstraints(min_length=1)] | None = None
    """Where the body's mail goes, as committee-info.yaml's `:mail` writes it, kept as written: the private list's
    address, or the mail domain the body's lists are on (`mail_lists`).
    Absent where nothing says, and the lists are named from the site. Since 1.3."""
    reports_to: Id | None = None
    """The body an office's holder reports to, as the board's newest adopted decision on it set the line:
    `board` for the board, or the id of another office - `president` for the President. An office only, and
    absent where no decision the roster read set one - not the same as reporting to nobody. Since 1.4."""
    reports_to_since: Day | None = None
    """The day of the meeting whose decision set `reports_to`: a line from an earlier meeting, laid over
    the record after it, does not replace it. Only beside `reports_to`. Since 1.4."""
    description: str | None = None
    comment: str | None = None
    pmc: list[Membership] = pydantic.Field(default_factory=list)
    committers: list[Membership] | None = None
    """None where committers are not tracked for this body yet - not the same as a project with none."""
    former: list[Former] = pydantic.Field(default_factory=list)

    model_config = pydantic.ConfigDict(extra="forbid", populate_by_name=True, validate_assignment=True)

    @pydantic.model_validator(mode="after")
    def _a_line_is_an_offices(self) -> Body:
        if self.reports_to is not None and not self.kind.is_office:
            raise ValueError(f"{self.id} is a {self.kind}, and only an office has a reporting line")
        if self.reports_to_since is not None and self.reports_to is None:
            raise ValueError(f"{self.id} says when its line was set, and has no line")
        return self

    @property
    def current(self) -> bool:
        return self.retired is None

    def members(self) -> list[str]:
        """The uids on the PMC now."""
        return [m.uid for m in self.pmc if m.current]

    def document(self) -> dict[str, object]:
        """The wire form. Absent means absent: nothing unset is written, nor an empty history, nor a
        PMC roster on an office."""
        document = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        if not document.get("former"):
            document.pop("former", None)
        if self.kind.is_office and not document.get("pmc"):
            document.pop("pmc", None)
        return document


class IndexEntry(_Strict):
    id: Id
    kind: Kind
    name: Name
    current: bool


def index_of(bodies: list[Body]) -> list[IndexEntry]:
    """Every body, so a consumer wanting "the PMCs" reads one small file rather than all of them."""
    return [
        IndexEntry(id=b.id, kind=b.kind, name=b.name, current=b.current) for b in sorted(bodies, key=lambda b: b.id)
    ]


# --- where a body's mail goes -----------------------------------------------------------------------

_RE_DOMAIN_PREFIX: Final[re.Pattern[str]] = re.compile(r"https?://(?P<prefix>[\w-]+)\.apache\.org", re.IGNORECASE)

_FOUNDATION_LISTS: Final[Mapping[str, str]] = {
    "brand": "trademarks@apache.org",
    "fundraising": "fundraising-private@apache.org",
    "marketingandpublicity": "markpub@apache.org",
    "infrastructure": "private@infra.apache.org",
    "tooling": "tooling@apache.org",
    "concom": "planners@apachecon.org",
    "tac": "tac@apache.org",
    "diversity": "diversity@apache.org",
    "dataprivacy": "privacy@apache.org",
}
"""The private lists of the few bodies whose lists the Foundation runs somewhere other than their site's."""


def domain_prefix_of(site: str | None) -> str | None:
    """The apache.org subdomain a PMC's site sits on, which its mailing lists are named after."""
    if site is None:
        return None

    m = _RE_DOMAIN_PREFIX.match(site)
    if m is None:
        _LOGGER.warning("could not parse domain prefix from site '%s'", site)
        return None

    # a host is the same whatever its case: BOYAU.apache.org is boyau's, and WWW.apache.org is www
    return m.group("prefix").lower()


def list_domain(kind: str, site: str | None) -> str | None:
    """The apache.org subdomain a body's lists are named after: only a PMC's (tac.apache.org's list is
    tac@apache.org), and never www, the Foundation's own site - there is no `private@www.apache.org`."""
    prefix = domain_prefix_of(site) if kind == Kind.PMC else None
    return None if prefix == "www" else prefix


def mail_lists(body_id: str, kind: str, site: str | None, mail: str | None = None) -> tuple[str | None, str | None]:
    """`(the private list, the development list)` of a body, either of which may be unknown: from its recorded
    `mail` - an address, else the mail domain its lists are on, whatever its kind - else from the subdomain
    `list_domain` gives a PMC, else from the few the Foundation runs elsewhere. A PMC's development list is on
    its mail domain, or where `mail` is an address, on its site's subdomain. A host is read in lower case."""
    prefix = list_domain(kind, site)
    pmc = kind == Kind.PMC
    dev = "general" if body_id in ("incubator", "attic") else "dev"
    on_site = f"{prefix}.apache.org" if prefix else None
    if mail and "@" in mail:
        local, host = mail.rsplit("@", 1)
        return f"{local}@{host.lower()}", f"{dev}@{on_site}" if pmc and on_site else None
    if (domain := mail.lower() if mail else on_site) is not None:
        return f"private@{domain}", f"{dev}@{domain}" if pmc else None

    if body_id in _FOUNDATION_LISTS:
        return _FOUNDATION_LISTS[body_id], None

    return None, None


def private_list(body_id: str, kind: str, site: str | None, mail: str | None = None) -> str | None:
    """A body's private list, as its committee page's Communications card names it (`mail_lists`)."""
    return mail_lists(body_id, kind, site, mail)[0]


def list_subdomain(kind: str, site: str | None, mail: str | None = None) -> str | None:
    """The apache.org subdomain a body's lists are on, as the reporter feed's `mail_list` names it: a recorded
    mail domain under apache.org's, else the site's (`list_domain`). An address names one list and no
    subdomain."""
    host = mail.lower() if mail and "@" not in mail else ""
    return host.removesuffix(".apache.org") if host.endswith(".apache.org") else list_domain(kind, site)
