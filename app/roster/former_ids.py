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

"""A body named by an id it had before, read as named by the id it has now: a document of the board records feed
that names a body the record moved - a meeting published again, or a document written before the move - is laid
over the body it names (`feed.apply_document`), as the files are rendered over it (`rendering._body_for`)."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING, Any

from app.actions.board_record_client import ESTABLISH, ESTABLISH_OFFICE, RENAME

if TYPE_CHECKING:
    from app.roster.record import Body


def followed(document: dict[str, Any], bodies: dict[str, Body]) -> dict[str, Any]:
    """The document, each body it names under a former id named by the id the body has now (`current_ids`): a
    decision filed under it, the line it sets, an action's body and where its works go, and an office it appoints
    to. A copy where anything is followed. A rename's new id is never followed, and its old one is not where it
    leads to the new one: that is the rename the record has already, published again. An id the document establishes a
    body under, by a name other than the one the body that had it has now, is the new body's (`_anew`)."""
    current = current_ids(bodies)
    anew = _anew(document, current, bodies)
    current = {old: now for old, now in current.items() if old not in anew}
    if not current:
        return document
    document = copy.deepcopy(document)

    def follow(holder: dict[str, Any], key: str) -> None:
        if holder.get(key) in current:
            holder[key] = current[holder[key]]

    for decision in document.get("decisions", []):
        follow(decision, "entity")
        follow(decision, "reports_to")
        for action in decision.get("actions", []):
            if action.get("verb") != RENAME:
                follow(action, "project")
            elif current.get(action.get("previous")) != action.get("project"):
                follow(action, "previous")
            follow(action.get("destination") or {}, "project")
    for appointment in document.get("appointments", []):
        follow(appointment, "office")
    return document


def current_ids(bodies: dict[str, Body]) -> dict[str, str]:
    """`{former id: id}` for each id that one current body had before and the record holds no body under, current
    or ended: an id the record holds is that body's, and an id two current bodies had names neither."""
    claimed: dict[str, set[str]] = {}
    for body in bodies.values():
        if body.current:
            for former in body.former:
                claimed.setdefault(former.id, set()).add(body.id)
    return {old: ids.pop() for old, ids in claimed.items() if old not in bodies and len(ids) == 1}


def _anew(document: dict[str, Any], current: dict[str, str], bodies: dict[str, Body]) -> set[str]:
    """The former ids the document establishes a body under by another name than the body that had the id goes by:
    a new body that took the id, where the same name is the establishment of the body published again."""
    return {
        action["project"]
        for decision in document.get("decisions", [])
        for action in decision.get("actions", [])
        if action.get("verb") in (ESTABLISH, ESTABLISH_OFFICE)
        and action.get("project") in current
        and action.get("name") != bodies[current[action["project"]]].name
    }
