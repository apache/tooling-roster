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

"""How a consumer reads the board records feed: the publication log and each meeting's document, as BAT
core's API answers them (`app.api.routes.board_records`), and nothing else of it - and, for the roster's
check of an edit made round it, the decisions and appointments recorded since a given day
(`decisions_since`, `appointments_since`).

BAT's client (apache/tooling-agenda, app/actions/board_record_client.py), with only its way over HTTP, at
`board_records.url`: the feed runs in BAT core. `publications` asks `GET /api/board-records/publications`,
`document` `GET /api/board-records/<meeting>`, `decisions_since` `GET /api/board-records/decisions?since=<day>` and
`appointments_since` `GET /api/board-records/appointments?since=<day>`.

A route that refuses the request is `service_http.RefusedError`, which is not an `UnavailableError`: every
route answers a request with neither a session nor a JWT of a service it lets in 401 or 403, and the decisions
and the appointments answer anyone but the Secretary, the directors, BAT core and the roster 403. A request
presents a JWT signed as the roster (`asfauthz.quart.service_callers`).

The feed's words come with it (`app.actions.board_record_vocabulary` for an action's verb,
`app.actions.board_record_seats` for an appointment's): what a document spells them as is part of what
this answers.
"""

from __future__ import annotations

import datetime  # noqa: TC003 - pydantic reads the annotations at runtime
import itertools
import json
import re
from typing import TYPE_CHECKING, Any, Final, Literal

import pydantic
from asfauthz.quart.service_http import (
    RefusedError,  # the same class: a route that refuses the request
    UnavailableError,  # the same class, caught however the feed was asked
    remote,
)

from app import shape
from app.actions.board_record_seats import APPOINTED, DIRECTOR_SEATS, RESIGNED, SEATING
from app.actions.board_record_vocabulary import (
    CHAIR,
    ESTABLISH,
    ESTABLISH_OFFICE,
    RENAME,
    TERMINATE,
    TERMINATE_OFFICE,
    VERBS,
)

if TYPE_CHECKING:
    from asfauthz.quart.service_http import Remote

__all__ = [
    "APPOINTED",
    "CHAIR",
    "DIRECTOR_SEATS",
    "ESTABLISH",
    "ESTABLISH_OFFICE",
    "RENAME",
    "RESIGNED",
    "SEATING",
    "TERMINATE",
    "TERMINATE_OFFICE",
    "TOPIC",
    "VERBS",
    "Appointment",
    "Decision",
    "Publication",
    "RefusedError",
    "UnavailableError",
    "UnknownCursorError",
    "appointments_since",
    "decisions_since",
    "document",
    "publications",
]

TOPIC: Final[str] = "board-records"
"""BAT's pubsub topic, where a publication is announced once `pubsub.publish_url` is set.

Every consumer subscribes to it on a connection of its own (`app.roster.feed.listener` for the roster). While BAT
sets no publish url nothing is announced on it at all, and the roster catches up hourly (`app.tasks`)."""


def published_text(when: datetime.datetime) -> str:
    """A publication's time as the feed writes it, in a document and in the log alike: UTC, to the second."""
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _feed() -> Remote:
    """The feed, at `board_records.url`, which the configuration requires."""
    asked = remote("board_records")
    if asked is None:
        raise UnavailableError("board_records.url is not set")
    return asked


_PUBLISHED: Final[re.Pattern[str]] = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
"""`published` as the log writes it (`published_text`): UTC, to the second."""


class Publication(pydantic.BaseModel):
    """One entry of the log: a meeting published, and which time. `(meeting, sequence)` is the cursor, and
    `published` is written as the meeting's document writes it, so the two can be matched."""

    model_config = pydantic.ConfigDict(frozen=True, populate_by_name=True)

    agenda_id: str = pydantic.Field(alias="meeting")
    sequence: int
    published_at: datetime.datetime = pydantic.Field(alias="published")

    @pydantic.field_serializer("published_at")
    def _published(self, when: datetime.datetime) -> str:
        return published_text(when)

    def document(self) -> dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True)


class UnknownCursorError(LookupError):
    """The cursor names no publication in the log: the route answers 404 rather than everything, or
    nothing, either of which would be read as an answer."""


_NOT_THE_ROUTE: Final[str] = "the board records feed answered what its route does not"

_SEQUENCES: Final[int] = 10**18
"""A cursor's sequence is below this: the route reads at most 18 digits of it, and answers 400 past them."""


async def publications(after: tuple[str, int] | None = None) -> list[Publication]:
    """`GET /api/board-records/publications`, with `?after=<meeting>/<sequence>` where `after`: the log in
    cursor order, by meeting and then sequence, from the entry after `after`. `UnknownCursorError` for a
    cursor the log does not hold (404).

    A correction to a meeting earlier than the cursor sorts before it, so a reader that keeps only a
    cursor misses it: `app.roster.feed.consume` reads the whole log and keeps what it applied instead
    (docs/board-records-feed.md). So nothing in BAT passes `after` now; the route's `?after=` is as it was,
    for a consumer that pages by cursor.

    Over HTTP a cursor with no meeting, or a sequence below 0 or past 18 digits, is `UnknownCursorError`
    without asking, as it is in process: the log holds no such publication, and the route would answer 400.
    A log out of cursor order, with an entry not after `after` or a sequence below 1, is `UnavailableError`:
    read, it would have a consumer apply a publication twice, or one older than the cursor."""
    return await _log_at(_feed(), after)


_LOG: Final = pydantic.TypeAdapter(list[Publication])


async def _log_at(feed: Remote, after: tuple[str, int] | None) -> list[Publication]:
    if after is None:
        return _in_cursor_order(await feed.get("api", "board-records", "publications"), None)
    meeting, sequence = after
    if not meeting or not 0 <= sequence < _SEQUENCES:
        raise UnknownCursorError(f"{meeting}/{sequence}")
    cursor = f"{meeting}/{sequence}"
    # the route's 404 with a cursor is the cursor it does not hold
    answer = await feed.get("api", "board-records", "publications", params={"after": cursor}, missing_is_none=True)
    if answer is None:
        raise UnknownCursorError(cursor)
    return _in_cursor_order(answer, after)


def _in_cursor_order(answer: object, after: tuple[str, int] | None) -> list[Publication]:
    """`answer`, where it is what the route answers after `after`: entries each written to the second in UTC
    as the log writes them (`published_text`), each after the one before it, the first after `after`."""
    if not isinstance(answer, list) or not all(
        isinstance(entry, dict) and isinstance(when := entry.get("published"), str) and _PUBLISHED.fullmatch(when)
        for entry in answer
    ):
        raise UnavailableError(f"{_NOT_THE_ROUTE}: a time not written as the log writes it")
    log = _answered(_LOG, answer, frozenset({"meeting", "sequence", "published"}))
    cursors = [(entry.agenda_id, entry.sequence) for entry in log]
    ordered = itertools.pairwise(cursors if after is None else [after, *cursors])
    if any(sequence < 1 for _, sequence in cursors) or any(later <= earlier for earlier, later in ordered):
        raise UnavailableError(f"{_NOT_THE_ROUTE}: {cursors} after {after}")
    return log


def _not_a_meeting(meeting: str) -> bool:
    """Whether `meeting` cannot be asked as the one segment of `GET /api/board-records/<meeting>`: empty, `.`
    or `..`, which `service_http` refuses to send; with a `/`, which the server decodes into the path of
    another route; or the name of one of the feed's other routes, which answers in its place."""
    return meeting in {"", ".", "..", "publications", "decisions", "appointments"} or "/" in meeting


async def document(meeting: str) -> dict[str, Any] | None:
    """`GET /api/board-records/<meeting>`: the meeting's newest publication, as the feed's document, or
    None where it has never been published (404).

    A meeting that cannot be one segment of the route's path is None, and not asked
    (`_not_a_meeting`). An answer that is not a document of the meeting asked, with a sequence, is
    `UnavailableError`."""
    if _not_a_meeting(meeting):
        return None
    answer = await _feed().get("api", "board-records", meeting, missing_is_none=True)
    return None if answer is None else _of_the_meeting(answer, meeting)


def _of_the_meeting(answer: object, meeting: str) -> dict[str, Any]:
    """`answer`, where it is a document of `meeting` with a sequence, as `app.roster.feed.consume` reads one."""
    if (
        not isinstance(answer, dict)
        or answer.get("meeting") != meeting
        or type(sequence := answer.get("sequence")) is not int  # bool is an int, and no sequence
        or sequence < 1
    ):
        raise UnavailableError(f"{_NOT_THE_ROUTE} for {meeting}")
    return answer


class Decision(pydantic.BaseModel):
    """One decision the board took, authored or derived, as checking an edit against it reads it: where it
    was taken and what it is filed under, the day it was taken, its title and outcome, and its changes as the
    record holds them - and, for an office it created, whom the holder reports to (`BoardDecision.reports_to`).
    `origin` is `authored`, what BAT held when the Secretary applied the meeting, or `derived`, read back from
    the minutes: the same decision is often recorded once of each.

    `decided_on` is the meeting's day for a resolution voted at one, and the day consent completed for one
    adopted without a meeting, which is filed with a later meeting (`BoardDecision.decided_on`). It is the day
    `decisions_since` filters and orders by, and not `agenda_id`."""

    model_config = pydantic.ConfigDict(frozen=True)

    id: int
    origin: Literal["authored", "derived"]
    agenda_id: str
    decided_on: datetime.date
    entity_id: str | None
    title: str
    outcome: str | None
    changes: list[dict[str, Any]] | None
    reports_to: str | None


class Appointment(pydantic.BaseModel):
    """Who one meeting put into an office, or took out of it, as `verb` says."""

    model_config = pydantic.ConfigDict(frozen=True)

    agenda_id: str
    office_id: str
    person_uid: str | None
    verb: str


async def decisions_since(since: datetime.date) -> list[Decision]:
    """Every decision recorded, authored or derived, on or after `since`, newest first.

    `GET /api/board-records/decisions?since=<YYYY-MM-DD>`, which admits the Secretary and the directors. It
    admits BAT core and the roster by the JWT each signs (`asfauthz.quart.service_callers`), as the roster's catch-up
    calls it with no session: it holds what the feed withholds, and what is not yet published. An authored
    decision with no line has the derived one's (`lines_read_back`) - over HTTP as the route answers it, which
    has given it the line.

    Over HTTP a decision taken before `since`, or an answer not newest first - by `decided_on`, then by id,
    highest first - is `UnavailableError`: the route answers neither.
    """
    asked = {"since": since.isoformat()}
    answer = await _feed().get("api", "board-records", "decisions", params=asked)
    return _newest_first_since(_answered(_DECISIONS, answer, frozenset(Decision.model_fields)), since)


_DECISIONS: Final = pydantic.TypeAdapter(list[Decision])


def _newest_first_since(decisions: list[Decision], since: datetime.date) -> list[Decision]:
    """`decisions`, where they are what the route answers for `since` (`service.get_board_decisions_since`):
    each taken on or after it, each before the one after it by `decided_on` and then by id."""
    for decision in decisions:
        if decision.decided_on < since:
            raise UnavailableError(
                f"{_NOT_THE_ROUTE}: a decision before {since}, {decision.id} of {decision.decided_on}"
            )
    for earlier, later in itertools.pairwise(decisions):
        if (later.decided_on, later.id) >= (earlier.decided_on, earlier.id):
            raise UnavailableError(
                f"{_NOT_THE_ROUTE}: not newest first, {later.id} of {later.decided_on}"
                f" after {earlier.id} of {earlier.decided_on}"
            )
    return decisions


async def appointments_since(since: datetime.date) -> list[Appointment]:
    """Every appointment recorded on a meeting on or after `since`: who each one put into an office, which a
    decision's changes do not say for `ChangeOfficer`.

    `GET /api/board-records/appointments?since=<YYYY-MM-DD>`, which admits whom `decisions_since`'s route
    admits. Oldest meeting first, then in the order recorded - which, over HTTP, is the route's to keep: an
    appointment says neither its meeting's day nor its place in the record.
    """
    asked = {"since": since.isoformat()}
    answer = await _feed().get("api", "board-records", "appointments", params=asked)
    return _answered(_APPOINTMENTS, answer, frozenset(Appointment.model_fields))


_APPOINTMENTS: Final = pydantic.TypeAdapter(list[Appointment])


def _answered[T](adapter: pydantic.TypeAdapter[T], answer: object, keys: frozenset[str]) -> T:
    """What a route answered, as the call answers it in process; `UnavailableError` where it is not what the
    route answers, as for a body that does not parse (`service_http.outcome`). The route writes a list of
    entries each with every key of its model and no other, each value of its type: so a value of another type
    is refused rather than converted (`strict`), as `"2"` or `2.0` for a sequence would be."""
    if not isinstance(answer, list) or not all(isinstance(entry, dict) and entry.keys() == keys for entry in answer):
        raise UnavailableError(f"{_NOT_THE_ROUTE}: not a list of entries with the keys {sorted(keys)}")
    try:
        return adapter.validate_json(json.dumps(answer), strict=True)
    except pydantic.ValidationError as error:
        raise UnavailableError(f"{_NOT_THE_ROUTE}: {shape.described(error)}") from error
