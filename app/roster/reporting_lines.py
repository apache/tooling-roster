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

"""The line each office reports on, as the board records feed's decisions set it (`reports_to`, 2.1) - laid
over the record by `feed.apply_document` once a meeting's actions are (`laid_over`). See "Whom an office
reports to" in docs/roster-service.md.

The feed names a line by the id the record keeps the body under: `board`, or an office's id - `president` for the
President. The record's line, never a change the roster's own feed carries: the directory has nothing to do with it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from app.roster import changes
from app.roster.store import Change

if TYPE_CHECKING:
    from app.roster.record import Body


def laid_over(bodies: dict[str, Body], decisions: list[dict[str, Any]], on: str, noted: list[str]) -> list[Change]:
    """A meeting's lines laid over the record once its actions are (`set_by`), and every line that then ends
    at no office the record holds taken off - one the meeting's actions took away, an ended office's id that
    a new PMC took, say. What it changed; what it did not keep, or took off, is added to `noted`: not a
    refusal, since a missing line is never a reason the resolution was not carried out."""
    made = set_by(bodies, decisions, on, noted)
    for office, target in changes.drop_unheld_lines(bodies):
        made.append(Change(office, f"its line to {target} taken off: the roster holds no office {target}"))
        noted.append(f"the line of {office} to {target} taken off: the roster holds no office {target}")
    return made


def set_by(bodies: dict[str, Body], decisions: list[dict[str, Any]], on: str, noted: list[str]) -> list[Change]:
    """The line of the office each decision is filed under, where it set one: an office its actions created,
    or one that exists - "the office of X shall serve at the direction of the President". In the order the
    decisions are, so a later one in the meeting has the last word.

    A line that would close a loop is tried again once the meeting's other lines are laid, which may have
    opened it - two offices that swap places in one meeting - unless a later decision of the meeting set that
    office's line, which has the last word anyway."""
    made: list[Change] = []
    looped: list[tuple[int, str, str, str]] = []
    lines = [
        (decision["entity"], decision["reports_to"], decision["title"])
        for decision in decisions
        if decision.get("entity") is not None and decision.get("reports_to") is not None
    ]
    for at, (office, line, title) in enumerate(lines):
        try:
            made += _set(bodies, office, line, title, on)
        except changes.ClosesALoopError:
            looped.append((at, office, line, title))
        except changes.LineNotKeptError as ex:
            noted.append(str(ex))
    for at, office, line, title in looped:
        if any(later == office for later, _, _ in lines[at + 1 :]):
            continue
        try:
            made += _set(bodies, office, line, title, on)
        except changes.LineNotKeptError as ex:
            noted.append(str(ex))
    return made


def _set(bodies: dict[str, Body], office: str, line: str, title: str, on: str) -> list[Change]:
    if changes.set_line(bodies, office=office, reports_to=line, on=on):
        return [Change(office, f"reports to {line}: {title}")]
    return []
