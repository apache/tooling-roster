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

"""The tables of the roster's own database (`app.roster.database`), apart from BAT core's: the record, its
history and its changes, the places of the roster's own consumers in those, its own place in the board
records feed, what it read back from committee-info, and the people it has invited, who are not yet
committers. Read and written through `app.roster.service`, and `app.roster.invitations` for the
invitations."""

# NOTE: this module deliberately omits the __future__ annotations import: sqlmodel resolves
# the model fields at class creation and does not support postponed (string) annotations.

import datetime
import enum
from typing import Any

import sqlalchemy
import sqlmodel
from sqlalchemy import JSON, Index

from app.db.engine import UTCDateTime
from app.db.models import DBBase


class RosterBase(DBBase):
    """The roster's tables, on the one database of this service (`app.db`)."""


class Invitation(RosterBase, table=True):
    """Somebody a PMC voted in and invited, before they have an account. Their name and address are kept
    here, and nowhere in BAT's own database."""

    id: str = sqlmodel.Field(primary_key=True)
    """`inv-` and sixteen hex digits, which the invitation mail and the ICLA filed event carry."""
    body_id: str = sqlmodel.Field(index=True)
    name: str | None = None
    """Erased with the address once the invitation is accepted - the ICLA filed - or withdrawn: by then the
    ICLA is Secretary records' to keep, or there is nothing left to send."""
    email: str | None = sqlmodel.Field(default=None, index=True)
    pmc: bool = False
    """Whether the PMC seat is offered as well as commit rights."""
    vote: str | None = None
    by: str
    """The uid of the PMC member who invited them, whom the mail comes from."""
    at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )
    state: str = "invited"
    """`invited`, `withdrawn`, `icla-filed`, `account-requested` or `account-created`."""
    state_at: datetime.datetime | None = sqlmodel.Field(default=None, sa_column=sqlalchemy.Column(UTCDateTime))
    mailed: bool = False
    """Whether BAT sent the invitation, or had no mail server and left it to the member."""
    uid: str | None = None
    """The account it led to, once Infra made one - or the one the candidate asked for, before."""


class RosterBody(RosterBase, table=True):
    """One body in the roster record, as its document. See `app.roster.record.Body`.

    A document per row rather than a table per field: the document is the contract, validated
    against schema/roster-1.4.json before it is written, and a schema change is a new minor rather
    than a migration. `kind` and `current` are copied out of it so the index is a query.
    """

    id: str = sqlmodel.Field(primary_key=True)
    kind: str = sqlmodel.Field(index=True)
    current: bool = sqlmodel.Field(index=True)
    document: dict[str, Any] = sqlmodel.Field(sa_column=sqlalchemy.Column(JSON, nullable=False))
    updated_at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class RosterLayout(RosterBase, table=True):
    """What committee-info.txt and .yaml carry that the record does not: names beside uids, remarks,
    order, widths, headers, and the "Next month" list. The renderer's, and nobody else's -
    `app.roster.layout.Layout`."""

    name: str = sqlmodel.Field(primary_key=True)
    layout: dict[str, Any] = sqlmodel.Field(sa_column=sqlalchemy.Column(JSON, nullable=False))
    read_at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class RosterEvent(RosterBase, table=True):
    """One change to the roster, and where it came from.

    The documents say what is true now and when each membership began and ended; this says who made
    each change and on what authority - a board decision, a correction through the API, an import.
    """

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    body_id: str = sqlmodel.Field(index=True)
    source: str
    """`seed`, `feed`, `api` or `import`."""
    by: str | None = sqlmodel.Field(default=None)
    """The uid behind an API change."""
    publication: str | None = sqlmodel.Field(default=None)
    """`<meeting>/<sequence>` for a change the feed made. Not an agenda id column: a rescheduled
    meeting moves what is keyed on it, and this is history of what was read, under the name it had."""
    summary: str
    vote: str | None = sqlmodel.Field(default=None)
    """A link to the PMC's vote, given by whoever added a committer."""
    at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class RosterChange(RosterBase, table=True):
    """One change the roster made, as its consumers read it - the roster's own feed. See
    `app.roster.change_feed`.

    Not `RosterEvent`, which says in a sentence who changed a body and on what authority: this says what
    changed - who joined which body, who chairs it now - for a consumer to act on, in the order the
    roster made the changes. The id is the cursor.
    """

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    body_id: str = sqlmodel.Field(index=True)
    body_kind: str
    body_name: str
    change: str
    """What happened to the body, one of `app.roster.change_feed.What`."""
    uid: str | None = sqlmodel.Field(default=None)
    """Who joined or left, or who chairs or holds it now. None for a chair or holder vacated."""
    detail: str | None = sqlmodel.Field(default=None)
    """The id a renamed body had."""
    source: str | None = sqlmodel.Field(default=None)
    """Where the change came from, as `RosterEvent.source` says: None for a change logged before it was
    kept."""
    by: str | None = sqlmodel.Field(default=None)
    publication: str | None = sqlmodel.Field(default=None)
    vote: str | None = sqlmodel.Field(default=None)
    at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class RosterReading(RosterBase, table=True):
    """A reading of committee-info that succeeded: the first, which seeded the roster, and each one since
    (`feed.reread`). An edit made round the roster is logged when it is read, so the change log
    (`RosterChange`) holds all that changed in a stretch of time only where readings follow each other
    closely through it (`app.roster.membership_log`)."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    source: str
    """`seed` for the first reading, which seeded the roster; `reread` for each one since."""
    at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class RosterHistory(RosterBase, table=True):
    """Somebody who joined or left a body's PMC, or its committers, before the roster's change log began, as
    an older source has it (apache/tooling-migration#37). Never in `RosterChange`, which is consumed: what
    is here is answered (`app.roster.membership_log`), and not carried into LDAP or announced."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    body_id: str = sqlmodel.Field(index=True)
    """The body's id in the record when the row was written: a backfill resolves the name its source gives,
    and a rename the roster makes later moves the row along (`service.save_roster`). So an id another body
    takes later starts with no history."""
    role: str
    """`pmc` or `committers`, as `membership_log.ROLES` names them."""
    change: str
    """`joined` or `left` for the PMC, `committer-joined` or `committer-left` for the committers."""
    uid: str
    on: str | None = sqlmodel.Field(default=None)
    """The day it happened, `YYYY-MM-DD`, where the source gives one."""
    after: datetime.datetime | None = sqlmodel.Field(default=None, sa_column=sqlalchemy.Column(UTCDateTime))
    """Where the source gives no day: the time of the last reading that does not show the change yet. None
    where there is none before it."""
    by: datetime.datetime = sqlmodel.Field(sa_column=sqlalchemy.Column(UTCDateTime, nullable=False))
    """The time of the first reading that shows the change."""
    source: str
    """`backfill:committee-info` or `backfill:reporter`."""
    evidence: str | None = sqlmodel.Field(default=None)
    """What the source read: two svn revisions, or reporter's date."""


class RosterHistoryCoverage(RosterBase, table=True):
    """From when to when one source's history of a body's role is whole, and the windows in it that could not
    be read. A role is covered where the change log or one of these covers it (`app.roster.membership_log`).
    One row per body, role and source: a backfill replaces it with its rows (`service.replace_history`)."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    body_id: str
    """Found through the unique index below, whose first column it is."""
    role: str
    source: str
    covered_from: datetime.datetime = sqlmodel.Field(sa_column=sqlalchemy.Column(UTCDateTime, nullable=False))
    covered_until: datetime.datetime = sqlmodel.Field(sa_column=sqlalchemy.Column(UTCDateTime, nullable=False))
    gaps: list[dict[str, str]] = sqlmodel.Field(default_factory=list, sa_column=sqlalchemy.Column(JSON, nullable=False))
    """Each window that could not be read, as `{"from": ..., "until": ...}` in ISO 8601."""

    __table_args__ = (Index(None, "body_id", "role", "source", unique=True),)


class RosterReadback(RosterBase, table=True):
    """A change of a kind only the board decides, which the roster found in committee-info.txt or .yaml
    as it read them back - an edit made round it, by hand or by Whimsy - and the board decision it found
    for it, or none. See `app.roster.readback`."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    body_id: str = sqlmodel.Field(index=True)
    body_name: str
    change: str
    """`established`, `ended`, `renamed`, `chair` or `holder`."""
    body_kind: str | None = sqlmodel.Field(default=None)
    """The kind of body the change is about (`Kind`), which the decision must be about too. None on a row kept
    before it was."""
    summary: str
    """What changed, in a sentence."""
    was: str | None = sqlmodel.Field(default=None)
    now: str | None = sqlmodel.Field(default=None)
    """For a change of who holds a chair or an office, the uid before and after."""
    decision_id: int | None = sqlmodel.Field(default=None)
    """The `BoardDecision` that carries a change of this kind on this body, where one was found."""
    decision_title: str | None = sqlmodel.Field(default=None)
    decision_agenda: str | None = sqlmodel.Field(default=None)
    decision_says_who: bool = sqlmodel.Field(default=False)
    """For a change of who holds a chair or an office, whether the decision names the person: one that
    names nobody carries a change of this kind, and may not be this one."""
    checked: bool = sqlmodel.Field(default=True)
    """False where the board's decisions could not be read, and nothing was looked for: not a finding
    that there is no decision."""
    at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class ChangeCursor(RosterBase, table=True):
    """How far one of the roster's own consumers of its changes has got - the notices
    (`app.roster.notices`) - and where it stopped. The directory keeps its place in its own database."""

    consumer: str = sqlmodel.Field(primary_key=True)
    applied_through: int = sqlmodel.Field(default=0)
    """The id of the last change carried out, or deliberately not."""
    stopped_at: int | None = sqlmodel.Field(default=None)
    """The change that failed, which every later one waits behind until it goes through."""
    detail: str | None = sqlmodel.Field(default=None)
    at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )


class ConsumptionState(enum.StrEnum):
    """What a consumer of the board records feed made of one publication."""

    APPLIED = "applied"
    FAILED = "failed"
    """Tried and not done. Tried again at the next catch-up."""
    SKIPPED = "skipped"
    """Deliberately not applied - an instance in `dev_mode` writes no directory, and a roster seeded
    from files that already carry a publication has nothing to apply from it."""
    SUPERSEDED = "superseded"
    """A later sequence of the same meeting was published before this one was applied, and carries
    everything this one did."""


class FeedConsumption(RosterBase, table=True):
    """What the roster did with one publication of the board records feed: its place in the feed, which it
    keeps itself, as a consumer outside BAT would (`app.roster.feed`). Copied from BAT core's database,
    where it was kept until series PR 8c of apache/tooling-migration#5. See docs/roster.md."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    consumer: str = sqlmodel.Field(index=True)
    agenda_id: str = sqlmodel.Field(index=True)
    sequence: int
    state: ConsumptionState
    detail: str | None = sqlmodel.Field(default=None)
    """Why it failed, or what in the record the consumer could not carry out."""
    ran_at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )

    __table_args__ = (Index(None, "consumer", "agenda_id", "sequence", unique=True),)


class SystemBanner(RosterBase, table=True):
    """What an admin last said to every reader of the roster, and whether it is read-only while it says it
    (`app.read_only`). The newest row is the one in force, and a row with no message and `read_only` off clears it.
    Rows are never changed or deleted, so an earlier message can be used again."""

    id: int | None = sqlmodel.Field(default=None, primary_key=True)
    message: str
    read_only: bool = False
    set_by: str
    """The uid of the admin who set it."""
    set_at: datetime.datetime = sqlmodel.Field(
        default_factory=lambda: datetime.datetime.now(datetime.UTC),
        sa_column=sqlalchemy.Column(UTCDateTime, nullable=False),
    )
