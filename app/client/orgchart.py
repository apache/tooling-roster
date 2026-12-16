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
"""The org chart page, `/orgchart`: the roster's chart (`app.roster.orgchart`) as a tree under the board, for anybody.

Each entry sits under the entry it reports to. What cannot be placed under the board goes in one section of its own,
"Reporting line not on record", each with the reason: no line on record, a line to a body that has ended, a President's
committee with no current President, or a line that leads back to itself. What reports to one of those sits under it
there. Indenting stops at three levels; below that, an entry is listed beside its parent's siblings and says whom it
reports to. BAT's page, as it was before the roster moved out (apache/tooling-agenda `app/client/org_chart.py`), but
for the board history of each office on www.apache.org, which BAT core works out from the published minutes and the
roster cannot read (#49). See "The org chart" in docs/roster.md.
"""

from __future__ import annotations

import dataclasses
import time
from typing import TYPE_CHECKING, Any, Final

from app.client import bodies
from app.roster import orgchart, store
from app.roster.record import BOARD, Kind

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence


MAX_DEPTH: Final[int] = 3
"""How many levels the tree indents: the board, what reports to it, and what reports to those."""

KINDS: Final[tuple[tuple[str, str], ...]] = (
    ("executive-office", "Executive Officers"),
    ("additional-office", "Additional Officers"),
    ("board-committee", "Board Committees"),
    ("presidents-committee", "President's Committees"),
)
"""The kinds below the board, in the order a parent lists them, and what a group of each is headed."""

_ORDER: Final[dict[str, int]] = {kind: index for index, (kind, _) in enumerate(KINDS)}

NO_LINE: Final[str] = "No board resolution on record says whom it reports to."
NO_PRESIDENT: Final[str] = "A President's committee reports to the President, and there is no current President."
ENDED: Final[str] = "It reported to an office or committee that has ended."
CIRCULAR: Final[str] = "Its reporting line leads back to itself."


@dataclasses.dataclass(frozen=True)
class Node:
    """One entry of the chart, and what reports to it."""

    entry: Mapping[str, Any]
    children: tuple[Node, ...] = ()
    reason: str | None = None
    """Why it is not under the board, for an entry at the top of the not-on-record section."""
    via: str | None = None
    """The name of the entry it reports to, where indenting stopped and it is listed beside that entry."""

    @property
    def id(self) -> str:
        return self.entry["id"]

    @property
    def name(self) -> str:
        return self.entry["name"]

    @property
    def is_office(self) -> bool:
        return self.entry["kind"] in ("executive-office", "additional-office")

    @property
    def groups(self) -> list[tuple[str, list[Node]]]:
        """The children by kind, each kind under its heading, in `KINDS` order."""
        return [
            (heading, members)
            for kind, heading in KINDS
            if (members := [child for child in self.children if child.entry["kind"] == kind])
        ]


@dataclasses.dataclass(frozen=True)
class Chart:
    board: Node
    not_on_record: tuple[Node, ...]

    def nodes(self) -> Iterable[Node]:
        """Every node, the board's tree first."""
        stack = [*reversed(self.not_on_record), self.board]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(reversed(node.children))


def _key(entry: Mapping[str, Any]) -> tuple[int, str, str]:
    return _ORDER.get(entry["kind"], len(_ORDER)), entry["name"].casefold(), entry["id"]


def _reason(entry: Mapping[str, Any], ids: set[str]) -> str | None:
    """Why `entry` cannot be placed under the entry it reports to, or None where it can."""
    if entry["kind"] == "board":
        return None
    if entry["reports_to"] is None:
        return NO_PRESIDENT if entry["kind"] == "presidents-committee" else NO_LINE
    if entry["reports_to"] not in ids:
        return ENDED
    return None


_BOARD_ENTRY: Final[Mapping[str, Any]] = {
    "id": BOARD,
    "name": "Board of Directors",
    "kind": "board",
    "holder": None,
    "reports_to": None,
    "basis": "root",
}
"""The board, where the chart names none: every line may end at it."""


class _Tree:
    """Each entry placed once: under the entry it reports to, or at the top of a tree of its own."""

    def __init__(self, entries: Sequence[Mapping[str, Any]], ids: set[str]) -> None:
        self.below: dict[str, list[Mapping[str, Any]]] = {}
        for entry in entries:
            if entry["kind"] != "board" and _reason(entry, ids) is None:
                self.below.setdefault(entry["reports_to"], []).append(entry)
        self.placed: set[str] = set()

    def _under(self, entry: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        return self.below.get(entry["id"], [])

    def walk(
        self, entry: Mapping[str, Any], depth: int, reason: str | None = None, via: str | None = None
    ) -> list[Node]:
        """`entry` and what reports to it, nested to `MAX_DEPTH`; below that, listed beside it."""
        self.placed.add(entry["id"])
        if depth < MAX_DEPTH:
            children = [node for child in self._under(entry) for node in self._unplaced(child, depth + 1)]
            return [Node(entry, tuple(children), reason, via)]
        beside = [node for child in self._under(entry) for node in self._unplaced(child, depth, entry["name"])]
        return [Node(entry, (), reason, via), *beside]

    def _unplaced(self, entry: Mapping[str, Any], depth: int, via: str | None = None) -> list[Node]:
        return [] if entry["id"] in self.placed else self.walk(entry, depth, via=via)


def build(entries: Sequence[Mapping[str, Any]]) -> Chart:
    """The tree `entries` make (`client.orgchart`), with the board at its top."""
    entries = sorted(entries, key=_key)
    board = next((entry for entry in entries if entry["kind"] == "board"), _BOARD_ENTRY)
    ids = {entry["id"] for entry in entries} | {board["id"]}
    tree = _Tree(entries, ids)
    (root,) = tree.walk(board, 1)
    apart: list[Node] = []
    for entry in entries:
        if entry["id"] not in tree.placed and (reason := _reason(entry, ids)) is not None:
            apart += tree.walk(entry, 1, reason)
    # what is left leads, by its line, into a loop: the loop's first body heads it, the rest under it
    by_id = {entry["id"]: entry for entry in entries}
    for entry in entries:
        if entry["id"] not in tree.placed and entry["kind"] != "board":
            apart += tree.walk(_loop_head(entry, by_id), 1, CIRCULAR)
    return Chart(root, tuple(apart))


def _loop_head(entry: Mapping[str, Any], by_id: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any]:
    """The first, in chart order, of the bodies on the loop that `entry`'s line leads into."""
    seen: list[str] = []
    while entry["id"] not in seen:
        seen.append(entry["id"])
        entry = by_id[entry["reports_to"]]
    loop = seen[seen.index(entry["id"]) :]
    return min((by_id[id_] for id_ in loop), key=_key)


@dataclasses.dataclass(frozen=True)
class Page:
    """What the page shows: the chart, who holds each seat on it by name, each body's page, and how many PMCs report
    to the board beside it."""

    chart: Chart
    names: dict[str, str]
    pages: dict[str, str]
    pmcs: int


NAMES_FOR: Final = 300.0
"""How long, in seconds, the page keeps the names it read: as long as a reader may keep the page itself. The page is
anybody's, and each reading of the names asks the directory for every account."""

_NAMES: Final[dict[str, tuple[float, dict[str, str]]]] = {}
"""The names last read, and when, under one key."""


async def _names(record: store.Roster) -> dict[str, str]:
    """Who each person is by name, as a body's page names them (`bodies.people_named`), read again once `NAMES_FOR` has
    passed."""
    now = time.monotonic()
    kept = _NAMES.get("names")
    if kept is not None and now - kept[0] < NAMES_FOR:
        return kept[1]
    names = await bodies.people_named(record)
    _NAMES["names"] = (now, names)
    return names


async def page(body_page: Callable[[str], str]) -> Page | None:
    """The page, or None before the record is first read: as `GET /api/roster/orgchart` answers it, a read anybody may
    make does not seed the record."""
    entries = await orgchart.answer()
    if entries is None:
        return None
    record = await store.load()
    chart = build(entries)
    pmcs = sum(1 for body in record.bodies.values() if body.kind == Kind.PMC and body.current)
    return Page(
        chart=chart,
        names=await _names(record),
        pages={node.id: body_page(node.id) for node in chart.nodes()},
        pmcs=pmcs,
    )
