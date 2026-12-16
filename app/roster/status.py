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

"""What the roster says of itself on BAT's server status page, asked through `client.status`: what it made
of each publication of the board records feed, its newest changes, how far its notices have got, and the
last round trip of committee-info."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from app.actions import board_record_client
from app.roster import change_feed, feed, files, notices, service

if TYPE_CHECKING:
    from app.roster.tables import FeedConsumption

NEWEST_CHANGES: Final[int] = 24
"""How many of the newest changes are answered, besides the one asked for by id."""


def _what_became_of(consumption: FeedConsumption | None, held_by: str | None) -> tuple[str, bool]:
    """What the roster made of one publication, in words, and whether it is still to finish. "Not applied
    yet" rather than "not tried": a catch-up can stop before it records anything - the roster seeding
    itself from the files - and that is not a publication nobody has tried."""
    if consumption is not None and consumption.state in feed.DONE:
        return str(consumption.state), False
    if held_by is not None:
        return f"waiting on {held_by}", True
    if consumption is not None:
        return str(consumption.state), True
    return "not applied yet", True


async def _publications() -> tuple[list[dict[str, Any]], str | None]:
    """Every publication of the feed, in cursor order, with what the roster made of it. A failure stops the
    roster there, and everything after it waits on that failure (`feed.held_behind`). None, and why, where
    the feed cannot be asked for its log or refuses: the page says so rather than failing."""
    try:
        publications = await board_record_client.publications()
    except (board_record_client.UnavailableError, board_record_client.RefusedError) as ex:
        return [], f"{type(ex).__name__}: {ex}"
    consumptions = await service.get_feed_consumptions(feed.CONSUMER)
    consumed = {(c.agenda_id, c.sequence): c for c in consumptions}
    held = feed.held_behind(publications, consumptions)
    answer = []
    for publication in publications:
        key = (publication.agenda_id, publication.sequence)
        consumption = consumed.get(key)
        state, unfinished = _what_became_of(consumption, held.get(key))
        answer.append(
            {
                "meeting": publication.agenda_id,
                "sequence": publication.sequence,
                "state": state,
                "detail": None if consumption is None else consumption.detail,
                "finished": not unfinished,
            }
        )
    return answer, None


async def _changes(including: int | None) -> list[dict[str, Any]]:
    """The newest changes, newest first, each with what it did in words - and the one with id `including`
    after them, however old, where it is not among them."""
    changes = list(await service.get_latest_roster_changes(NEWEST_CHANGES))
    if including is not None and all(change.id != including for change in changes):
        asked = await service.get_roster_change(including)
        changes += [asked] if asked is not None else []
    return [{**change.model_dump(), "description": change_feed.describe(change)} for change in changes]


def _drift() -> dict[str, Any] | None:
    """The last daily comparison of the record with the files: the first lines of each file's diff, and
    how long the whole of it is."""
    drift = files.last_drift()
    if drift is None:
        return None
    return {
        "checked_at": drift.checked_at,
        "differences": {
            file: {"preview": lines[: files.PREVIEW_LINES], "total": len(lines)}
            for file, lines in drift.differences.items()
        },
        "gaps": drift.gaps,
        "missing_people": drift.missing_people,
        "additions": drift.additions,
    }


async def document(including: int | None = None) -> dict[str, Any]:
    """The roster's part of the server status page, as `client.status` answers it."""
    cursor = await service.get_change_cursor(notices.CONSUMER)
    publications, unread = await _publications()
    return {
        "publications": publications,
        "publications_error": unread,
        "changes": await _changes(including),
        "notices": {
            "applied_through": cursor.applied_through,
            "stopped_at": cursor.stopped_at,
            "detail": cursor.detail,
        },
        "drift": _drift(),
    }
