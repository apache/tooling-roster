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

"""The server log, as `/admin/server-log` reads it: the log file and the files the rotation moved it to, newest
first, an entry being a line with a date and a level and the lines after it that have none (a traceback). Read
whole each time: at 1 MiB a file and five backups (`app.webapp`), that is at most about 6 MiB. Taken from the
Board Agenda Tool's (apache/tooling-agenda)."""

from __future__ import annotations

import dataclasses
import re
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

BACKUPS: Final = 5
"""How many files the rotation keeps beside the log (`logging.handlers.RotatingFileHandler`, `backupCount`)."""

# a level Python has no name for is written as "Level 25"
_HEADER: Final = re.compile(r"\[(?P<date>[\d\-\s:.]+)] \[\d+] \[(?P<level>[^\]]+)] (?P<message>.*)")

Level = Literal["all", "warning", "error"]

_SHOWN: Final[dict[Level, frozenset[str] | None]] = {
    "all": None,
    "warning": frozenset({"WARNING", "ERROR", "CRITICAL"}),
    "error": frozenset({"ERROR", "CRITICAL"}),
}
"""The levels each filter keeps; None keeps every entry."""


@dataclasses.dataclass
class LogEntry:
    date: str
    level: str
    message: str


@dataclasses.dataclass(frozen=True)
class Page:
    """One page of the entries that match, the newest first: `first` and `last` count from 1 among all that match."""

    entries: list[LogEntry]
    matching: int
    number: int
    size: int

    @property
    def first(self) -> int:
        return (self.number - 1) * self.size + 1 if self.entries else 0

    @property
    def last(self) -> int:
        return self.first + len(self.entries) - 1 if self.entries else 0

    @property
    def newer(self) -> int | None:
        return self.number - 1 if self.number > 1 else None

    @property
    def older(self) -> int | None:
        return self.number + 1 if self.number * self.size < self.matching else None


def files(log: pathlib.Path) -> list[pathlib.Path]:
    """The log and its rotated backups that exist, the newest first:
    `roster.log`, then `roster.log.1` and on."""
    named = [log, *(log.with_name(f"{log.name}.{n}") for n in range(1, BACKUPS + 1))]
    return [path for path in named if path.is_file()]


def _entries(text: str) -> list[LogEntry]:
    """A file's entries in the order written. Lines before the first header are dropped, as no date or level can be
    given them: the rotation does not cut a record in two (it rotates before it writes one), so they come from a
    writer that does not use the formatter."""
    entries: list[LogEntry] = []
    for line in text.splitlines():
        if match := _HEADER.match(line):
            entries.append(LogEntry(match.group("date"), match.group("level"), match.group("message")))
        elif entries:
            entries[-1].message += f"\n{line}"
    return entries


def newest_first(log: pathlib.Path) -> Iterator[LogEntry]:
    """Every entry of the log and its backups, the newest first. Every file is opened before any is read: a rotation
    in between renames the files, and an open file is read as what it was. A file gone between the listing and the
    opening is left out rather than answered with an error."""
    opened = []
    try:
        for path in files(log):
            try:
                opened.append(path.open("rb"))
            except FileNotFoundError:
                continue
        for handle in opened:
            yield from reversed(_entries(handle.read().decode("utf-8", errors="replace")))
    finally:
        for handle in opened:
            handle.close()


@dataclasses.dataclass(frozen=True)
class Query:
    """Which page of which entries: those of `level` or above whose message holds `search` (ignoring case), in pages
    of `size`, page `number`. `seen` is how many matched when the reader began paging, or None on a first look."""

    level: Level = "all"
    search: str = ""
    number: int = 1
    size: int = 100
    seen: int | None = None


def page(log: pathlib.Path, query: Query) -> Page:
    """The page `query` asks for. Filtered before it is cut, so a filter finds what matches in every file. What was
    logged after `query.seen` matched is passed over, so that a page shows the entries it showed when the reader
    began paging, and the next one does not repeat the last ones of this."""
    level, search, number, size, seen = query.level, query.search, query.number, query.size, query.seen
    shown, needle = _SHOWN[level], search.casefold()
    matching = [
        entry
        for entry in newest_first(log)
        if (shown is None or entry.level in shown) and needle in entry.message.casefold()
    ]
    newer = len(matching) - seen if seen is not None and 0 <= seen <= len(matching) else 0
    held = matching[newer:]
    start = (number - 1) * size
    return Page(entries=held[start : start + size], matching=len(held), number=number, size=size)
