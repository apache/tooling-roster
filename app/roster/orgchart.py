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

"""The org chart: whom each current office, board committee and President's committee reports to, with the
board at the top. See "The org chart" in docs/roster.md.

A line is the record's where a decision set one (`Body.reports_to`). Where none did, a line by kind, worked
out here on every read and never stored: an executive office reports to the board, a board committee to the
board, a President's committee to the President. An assistant and an additional office have no line by
kind - whom they report to is a resolution's to say. Where no resolution has said, a line by default: an
assistant reports to the body its name is the assistant of - the Assistant Secretary to the Secretary - where the
chart has it, and every other office to the board. A President's committee with no President on the chart has no
line: what is missing there is the President's office, not the line.
"""

from __future__ import annotations

import enum
import re
from typing import TYPE_CHECKING, Any, Final

from app.roster import service, store
from app.roster.record import BOARD, BOARD_NAME, VACANT, Body, Kind

if TYPE_CHECKING:
    from collections.abc import Iterable

PRESIDENT: Final[str] = "president"
"""The President's office, by its id in the record."""

CHARTED: Final[frozenset[Kind]] = frozenset(
    {Kind.BOARD, Kind.BOARD_COMMITTEE, Kind.PRESIDENTS_COMMITTEE, Kind.EXECUTIVE_OFFICE, Kind.ADDITIONAL_OFFICE}
)
"""What the chart has an entry for. A PMC is not one: the page shows the PMCs as one line under the board."""

_RE_ASSISTANT: Final[re.Pattern[str]] = re.compile(
    r"^Assistant\b\s*(?:V\.\s*P\.|Vice\s+President,?)?\s*(?P<of>.*)$", re.IGNORECASE
)
"""committee-info.txt lists the Assistant Treasurer and the Assistant Secretary among the executive officers,
and neither reports to the board by its kind. `of` is the name of the body it is the assistant of: "Assistant
V.P. Legal Affairs" is Legal Affairs', "Assistant Vice President, Security" Security's."""


class Basis(enum.StrEnum):
    """Where an entry's `reports_to` comes from."""

    RESOLUTION = "resolution"
    """The record's line, which a board decision set."""
    KIND = "kind"
    """No decision set one; the line its kind gives it."""
    ROOT = "root"
    """The board, which reports to nobody."""
    DEFAULT = "default"
    """No decision set one, and its kind gives none: an assistant's principal, where the chart has it, or the
    board."""
    UNKNOWN = "unknown"
    """No line at all: a President's committee with no President on the chart. `reports_to` is null."""


def _by_kind(body: Body, current: set[str]) -> str | None:
    """The line a body's kind gives it, where it gives one to a body the chart has."""
    match body.kind:
        case Kind.BOARD_COMMITTEE:
            return BOARD
        case Kind.PRESIDENTS_COMMITTEE:
            return PRESIDENT if PRESIDENT in current else None
        case Kind.EXECUTIVE_OFFICE if _RE_ASSISTANT.match(body.name) is None:
            return BOARD
        case _:
            return None


def _by_default(body: Body, named: dict[str, str]) -> str:
    """The line an office no decision gave one, and its kind gives none, has by default: an assistant's to the body
    it is the assistant of, by name, and every other's to the board."""
    assistant = _RE_ASSISTANT.match(body.name)
    principal = named.get(_bare(assistant["of"])) if assistant is not None else None
    return principal or BOARD


_RE_TITLE: Final[re.Pattern[str]] = re.compile(r"^(?:V\.\s*P\.|Vice\s+President,?)\s*", re.IGNORECASE)
"""A title an office's name may lead with: "Vice President, W3C Relations" is the body "W3C Relations" names."""


def _bare(name: str) -> str:
    """A body's name as an assistant's name says it: without a leading "V.P." or "Vice President,", in any case."""
    return _RE_TITLE.sub("", name.strip()).casefold()


def _named(charted: list[Body]) -> dict[str, str]:
    """Each body by its bare name, an office before a committee of the same name: an assistant assists an officer."""
    named: dict[str, str] = {}
    for body in sorted(charted, key=lambda b: not b.kind.is_office):
        named.setdefault(_bare(body.name), body.id)
    return named


def _entry(body: Body, current: set[str], named: dict[str, str]) -> dict[str, Any]:
    if body.kind == Kind.BOARD:
        reports_to, basis = None, Basis.ROOT
    elif body.reports_to is not None:
        reports_to, basis = body.reports_to, Basis.RESOLUTION
    elif (reports_to := _by_kind(body, current)) is not None:
        basis = Basis.KIND
    elif body.kind.is_office:
        reports_to, basis = _by_default(body, named), Basis.DEFAULT
    else:
        basis = Basis.UNKNOWN
    holder = body.holder if body.kind.is_office else body.chair
    return {
        "id": body.id,
        "name": body.name,
        "kind": str(body.kind),
        "holder": None if holder == VACANT else holder,
        "reports_to": reports_to,
        "basis": str(basis),
    }


def chart(bodies: Iterable[Body]) -> list[dict[str, Any]]:
    """One entry for each current body the chart has, the board first and the rest in name order: `{id, name,
    kind, holder, reports_to, basis}`. `holder` is an office's holder or a committee's chair, by uid, and null
    for a vacancy or nobody named. A line to an office that has since ended is given as the record keeps it.
    The board is there whether or not the record holds it, since every line may end at it."""
    charted = sorted(
        (body for body in bodies if body.current and body.kind in CHARTED), key=lambda b: (b.name.casefold(), b.id)
    )
    current = {body.id for body in charted}
    named = _named(charted)
    board = next((body for body in charted if body.kind == Kind.BOARD), None) or Body(
        id=BOARD, kind=Kind.BOARD, name=BOARD_NAME
    )
    return [_entry(board, current, named)] + [
        _entry(body, current, named) for body in charted if body.kind != Kind.BOARD
    ]


async def answer() -> list[dict[str, Any]] | None:
    """What `GET /api/roster/orgchart` answers (`chart`), or None where the record has never been read from the
    files. A read anybody may make does not seed the record, nor wait on the lock that its writes take: the
    record is seeded by a signed-in read or by the feed's catch-up."""
    if not await store.is_seeded():
        return None
    rows = await service.get_current_roster_bodies(str(kind) for kind in CHARTED)
    return chart(Body.model_validate(row.document) for row in rows)
