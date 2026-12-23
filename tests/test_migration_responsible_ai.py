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
"""Migration 0010: the office Responsible AI, kept under the slug of its name, moves to `rai`, the id committee-info.yaml
and the alias table give it, remembering the old one; the board committee the yaml's entry was read as goes, with
its events. A record without the office is not changed, and one with anything else under `rai` stops the migration."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import alembic.command
import pytest
import sqlalchemy

from app import db

if TYPE_CHECKING:
    import pathlib

OFFICE: dict[str, Any] = {
    "schema": {"major": 1, "minor": 4},
    "id": "responsibleai",
    "kind": "additional-office",
    "name": "Responsible AI",
    "holder": "jgenender",
    "established": "2025-04-16",
    "reports_to": "president",
    "reports_to_since": "2025-04-16",
}
PHANTOM: dict[str, Any] = {
    "schema": {"major": 1, "minor": 4},
    "id": "rai",
    "kind": "board-committee",
    "name": "Responsible AI",
}
ASSISTANT: dict[str, Any] = {
    "schema": {"major": 1, "minor": 4},
    "id": "assistantrai",
    "kind": "additional-office",
    "name": "Assistant Responsible AI",
    "holder": "rubys",
    "reports_to": "responsibleai",
    "reports_to_since": "2025-05-21",
}


def _at_0009(path: pathlib.Path, *documents: dict[str, Any]) -> sqlalchemy.Engine:
    alembic.command.upgrade(db.alembic_config(path), "0009")
    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        for document in documents:
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO rosterbody (id, kind, current, document, updated_at)"
                    " VALUES (:id, :kind, 1, :document, '2026-12-02 04:15:00')"
                ),
                {"id": document["id"], "kind": document["kind"], "document": json.dumps(document)},
            )
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO rosterevent (body_id, source, summary, at)"
                    " VALUES (:id, 'seed', 'read from committee-info', '2026-12-02 04:15:00')"
                ),
                {"id": document["id"]},
            )
    return engine


def _bodies(engine: sqlalchemy.Engine) -> dict[str, tuple[str, dict[str, Any]]]:
    with engine.connect() as connection:
        rows = connection.execute(sqlalchemy.text("SELECT id, kind, document FROM rosterbody")).all()
    return {body_id: (kind, json.loads(document)) for body_id, kind, document in rows}


def _events(engine: sqlalchemy.Engine) -> list[str]:
    with engine.connect() as connection:
        return list(connection.execute(sqlalchemy.text("SELECT body_id FROM rosterevent ORDER BY id")).scalars())


def test_the_office_moves_to_rai_and_the_board_committee_of_that_id_goes(tmp_path) -> None:
    engine = _at_0009(tmp_path / "roster.db", OFFICE, PHANTOM, ASSISTANT)

    alembic.command.upgrade(db.alembic_config(tmp_path / "roster.db"), "0010")

    bodies = _bodies(engine)
    events = _events(engine)
    engine.dispose()
    assert sorted(bodies) == ["assistantrai", "rai"]
    kind, office = bodies["rai"]
    assert kind == "additional-office"
    assert office == {
        **OFFICE,
        "id": "rai",
        "former": [{"id": "responsibleai", "name": "Responsible AI"}],
    }
    assert bodies["assistantrai"][1]["reports_to"] == "rai"
    # the office's events stay under the id it had; the board committee's go with it
    assert events == ["responsibleai", "assistantrai"]


def test_the_office_moves_where_the_record_holds_nothing_under_rai(tmp_path) -> None:
    engine = _at_0009(tmp_path / "roster.db", OFFICE)

    alembic.command.upgrade(db.alembic_config(tmp_path / "roster.db"), "0010")

    bodies = _bodies(engine)
    engine.dispose()
    assert sorted(bodies) == ["rai"]
    assert bodies["rai"][1]["former"] == [{"id": "responsibleai", "name": "Responsible AI"}]


@pytest.mark.parametrize(
    "documents",
    [
        (),
        (PHANTOM,),
        ({**OFFICE, "retired": "2026-01-21"}, PHANTOM),
        ({**OFFICE, "name": "Responsible Artificial Intelligence"}, PHANTOM),
        ({**PHANTOM, "id": "responsibleai"}, PHANTOM),
    ],
    ids=["no bodies", "no office", "office ended", "another name", "not an office"],
)
def test_a_record_without_the_office_is_not_changed(tmp_path, documents: tuple[dict[str, Any], ...]) -> None:
    engine = _at_0009(tmp_path / "roster.db", *documents)
    before = (_bodies(engine), _events(engine))

    alembic.command.upgrade(db.alembic_config(tmp_path / "roster.db"), "0010")

    after = (_bodies(engine), _events(engine))
    engine.dispose()
    assert after == before


@pytest.mark.parametrize(
    "rai",
    [
        {**PHANTOM, "chair": "jgenender"},
        {**PHANTOM, "pmc": [{"uid": "rubys", "joined": "2025-04-16"}]},
        {**PHANTOM, "kind": "pmc", "name": "Rai"},
        {**PHANTOM, "holder": "jgenender"},
        {**PHANTOM, "committers": [{"uid": "rubys", "joined": "2025-04-16"}]},
    ],
    ids=["chaired", "with members", "a PMC", "held", "with committers"],
)
def test_anything_else_under_rai_stops_the_migration(tmp_path, rai: dict[str, Any]) -> None:
    engine = _at_0009(tmp_path / "roster.db", OFFICE, rai)

    with pytest.raises(RuntimeError, match="move one of them by hand"):
        alembic.command.upgrade(db.alembic_config(tmp_path / "roster.db"), "0010")

    bodies = _bodies(engine)
    engine.dispose()
    assert sorted(bodies) == ["rai", "responsibleai"]


def _logged(
    engine: sqlalchemy.Engine, changes: list[tuple[str, str]], readbacks: list[tuple[str, str | None, str]]
) -> None:
    """`changes` as `(body_id, body_kind)`, and `readbacks` as `(body_id, body_kind, summary)`, in that order."""
    with engine.begin() as connection:
        for body_id, kind in changes:
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO rosterchange (body_id, body_kind, body_name, change, at)"
                    " VALUES (:id, :kind, 'Responsible AI', 'established', '2026-12-02 04:15:00')"
                ),
                {"id": body_id, "kind": kind},
            )
        for body_id, kind, summary in readbacks:
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO rosterreadback (body_id, body_name, change, body_kind, summary, decision_says_who,"
                    " checked, at) VALUES (:id, 'Responsible AI', 'established', :kind, :summary, 0, 1,"
                    " '2026-12-02 04:15:00')"
                ),
                {"id": body_id, "kind": kind, "summary": summary},
            )


def _rows(engine: sqlalchemy.Engine, query: str) -> list[tuple[Any, ...]]:
    with engine.connect() as connection:
        return [tuple(row) for row in connection.execute(sqlalchemy.text(query))]


def test_the_board_committee_s_changes_and_readbacks_go_with_it(tmp_path) -> None:
    """All but the first change of the log, which says where the log began; and a readback about the board committee
    alone, by its kind or, kept before the kind was, by a summary that names it."""
    engine = _at_0009(tmp_path / "roster.db", OFFICE, PHANTOM)
    _logged(
        engine,
        [("rai", "board-committee"), ("responsibleai", "additional-office"), ("rai", "board-committee")],
        [
            ("rai", "board-committee", "Responsible AI listed"),
            ("rai", None, "Responsible AI no longer listed as a board committee"),
            ("rai", None, "chair none to jgenender"),
            ("responsibleai", "additional-office", "Responsible AI listed as an additional office"),
        ],
    )

    alembic.command.upgrade(db.alembic_config(tmp_path / "roster.db"), "0010")

    changes = _rows(engine, "SELECT id, body_id FROM rosterchange ORDER BY id")
    readbacks = _rows(engine, "SELECT body_id, summary FROM rosterreadback ORDER BY id")
    engine.dispose()
    assert changes == [(1, "rai"), (2, "responsibleai")]
    assert readbacks == [
        ("rai", "chair none to jgenender"),
        ("responsibleai", "Responsible AI listed as an additional office"),
    ]
