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
"""The shapes the roster's routes write their answers in, as BAT's client reads them (apache/tooling-agenda,
app/roster/client.py): a page of the change log (`Change`, `CHANGES_PER_READ`), and the roster's part of BAT's
server status page (`Status`). Copied from that client, so that the two say the same: a change to one is a change to
the contract, made in both.
"""

from __future__ import annotations

import datetime  # noqa: TC003 - pydantic reads the annotations at runtime
from typing import Any, Final

import pydantic

CHANGES_PER_READ: Final[int] = 1000
"""The most changes one read answers: the log only grows, and a reader at its start would take it whole."""


class Change(pydantic.BaseModel):
    """One entry of the roster's change log (`app.roster.change_feed`): what changed, for a consumer to act
    on. `id` is the cursor."""

    model_config = pydantic.ConfigDict(frozen=True, from_attributes=True)

    id: int
    body_id: str
    body_kind: str
    body_name: str
    change: str
    uid: str | None
    detail: str | None
    source: str | None
    by: str | None
    publication: str | None
    vote: str | None
    at: datetime.datetime

    def document(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class Consumed(pydantic.BaseModel):
    """What the roster made of one publication of the board records feed, in words - `applied`, `failed`,
    `waiting on <meeting>/<sequence>`, `not applied yet` - with why, where it says, and whether it is done
    with it: one that failed, or waits on one that did, is not."""

    model_config = pydantic.ConfigDict(frozen=True)

    meeting: str
    sequence: int
    state: str
    detail: str | None
    finished: bool


class Described(Change):
    """One of the roster's changes, with what it did in a few words."""

    description: str


class Cursor(pydantic.BaseModel):
    """How far one of the roster's consumers of its own changes has got, and the change it stopped at."""

    model_config = pydantic.ConfigDict(frozen=True)

    applied_through: int
    stopped_at: int | None
    detail: str | None


class Preview(pydantic.BaseModel):
    """The first lines of one file's diff, and how many lines the whole of it has."""

    model_config = pydantic.ConfigDict(frozen=True)

    preview: list[str]
    total: int


class Drift(pydantic.BaseModel):
    """The last daily round trip of committee-info: each file that does not come back byte for byte, what
    the files say that the record does not hold (`gaps`, those that are a person in `missing_people`), and
    what the record will add to the yaml. The whole diff of a file is the admin page's
    `/admin/roster-drift/<file>/diff`, which names the check by `checked_at`."""

    model_config = pydantic.ConfigDict(frozen=True)

    checked_at: datetime.datetime
    differences: dict[str, Preview]
    gaps: list[str]
    missing_people: list[str]
    additions: list[str]


class Status(pydantic.BaseModel):
    """The roster's part of BAT's server status page."""

    model_config = pydantic.ConfigDict(frozen=True)

    publications: list[Consumed]
    """Every publication of the board records feed, in the feed's cursor order - none where the feed cannot
    be asked for its log, or refuses, and `publications_error` says why."""
    publications_error: str | None = None
    changes: list[Described]
    """The newest 24 changes, newest first, then the one asked for, where it is older."""
    notices: Cursor
    """How far the notices have got in the changes."""
    drift: Drift | None
    """None until committee-info has been round-tripped since the roster started."""
