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
"""Responsible AI kept under the id committee-info.yaml gives it

Revision ID: 0010
Revises: 0009

The record kept the office Responsible AI under the slug of its name, `responsibleai`, and read committee-info.yaml's
entry `rai` as a board committee of its own, which nobody holds. The alias table now reads both as one office `rai`,
and a reading matches the record's bodies to the files' by id, so the office is moved to `rai` here, before the
first reading: it remembers `responsibleai` as its former id, and every office whose line ended at `responsibleai`
ends at `rai`. The office's events, changes and readbacks stay under `responsibleai`, by which its former id finds
them.

The board committee `rai` is removed, and what the record logged of it goes with it, so that it is not read as the
office's under the office's new id (`_phantom_rows_removed`). A record without the office - every instance but the
one that read it, and the test fixture - is not changed; one with anything under `rai` but that board committee
stops here, rather than have it overwritten.

The downgrade changes nothing: the office stays `rai`, and the board committee and its rows are not put back. So a
rollback after this has run - the downgrade to 0009, then the code before the alias - brings the duplicate back: without
the alias, the files read as the office `responsibleai` and a board committee `rai` again. Moving it again then takes
a migration of its own, since this one has run.

Plain SQL and JSON on the tables as they are at this revision, not the app's models, which change later.
"""

import json
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FROM, TO, NAME = "responsibleai", "rai", "Responsible AI"
_OFFICES = ("additional-office", "executive-office")


def _document(connection: sa.Connection, body_id: str) -> dict[str, Any] | None:
    row = connection.execute(sa.text("SELECT document FROM rosterbody WHERE id = :id"), {"id": body_id}).first()
    if row is None:
        return None
    return row[0] if isinstance(row[0], dict) else json.loads(row[0])


def _the_office(document: dict[str, Any] | None) -> bool:
    """Whether the record's `responsibleai` is the office to move: current, an office, and named Responsible AI."""
    return (
        document is not None
        and document.get("kind") in _OFFICES
        and document.get("retired") is None
        and document.get("name") == NAME
    )


def _the_phantom(document: dict[str, Any]) -> bool:
    """Whether the record's `rai` is what committee-info.yaml's entry read as: a board committee nobody chairs or
    holds, and nobody was ever on."""
    return (
        document.get("kind") == "board-committee"
        and document.get("chair") is None
        and document.get("holder") is None
        and not document.get("pmc")
        and not document.get("committers")
    )


def _lines_followed(connection: sa.Connection) -> None:
    """Every office whose line ends at the moved office, ending at its new id."""
    for body_id, stored in connection.execute(sa.text("SELECT id, document FROM rosterbody")).all():
        document = stored if isinstance(stored, dict) else json.loads(stored)
        if document.get("reports_to") == FROM:
            document["reports_to"] = TO
            connection.execute(
                sa.text("UPDATE rosterbody SET document = :document WHERE id = :id"),
                {"document": json.dumps(document), "id": body_id},
            )


def _phantom_rows_removed(connection: sa.Connection) -> None:
    """What the record logged of the board committee `rai`, all of it before the office moved there.

    Its events: the events of a body are found under each id it has had, and those under `responsibleai` would end
    where the first event under `rai` begins (`service.get_body_events`). Its changes, of kind `board-committee`,
    which `service.get_body_changes` reads as the office's - except the first change of the log, which says where
    the log began (`membership_log._log_began`). A consumer's place is an id it reads after
    (`service.get_roster_changes`), which a change taken out leaves where it was. Its readbacks
    about the board committee - kept with its kind, or kept before the kind was (`0008`) with a summary that names
    it - which the Secretary would read as edits of the office."""
    ids = {"id": TO}
    connection.execute(sa.text("DELETE FROM rosterevent WHERE body_id = :id"), ids)
    connection.execute(
        sa.text(
            "DELETE FROM rosterchange WHERE body_id = :id AND body_kind = 'board-committee'"
            " AND id > (SELECT MIN(id) FROM rosterchange)"
        ),
        ids,
    )
    connection.execute(
        sa.text(
            "DELETE FROM rosterreadback WHERE body_id = :id AND (body_kind = 'board-committee'"
            " OR (body_kind IS NULL AND summary LIKE '%listed as a board committee'))"
        ),
        ids,
    )


def upgrade() -> None:
    """Upgrade schema."""
    connection = op.get_bind()
    office = _document(connection, FROM)
    if office is None or not _the_office(office):
        return
    phantom = _document(connection, TO)
    if phantom is not None and not _the_phantom(phantom):
        raise RuntimeError(
            f"the roster holds {FROM}, the office {NAME}, and {TO} is a {phantom.get('kind')} that is not the board"
            f" committee committee-info.yaml's entry {TO} was read as: move one of them by hand before starting"
        )
    if phantom is not None:
        _phantom_rows_removed(connection)
        connection.execute(sa.text("DELETE FROM rosterbody WHERE id = :id"), {"id": TO})
    office["id"] = TO
    office["former"] = [*office.get("former", []), {"id": FROM, "name": NAME}]
    connection.execute(
        sa.text("UPDATE rosterbody SET id = :to, document = :document WHERE id = :from"),
        {"to": TO, "document": json.dumps(office), "from": FROM},
    )
    _lines_followed(connection)


def downgrade() -> None:
    """Nothing: the office is not moved back, and the board committee and its rows are not put back. A rollback
    after this has run brings the duplicate back (see the module's docstring)."""
