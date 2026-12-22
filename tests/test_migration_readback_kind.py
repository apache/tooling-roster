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
"""Migration 0008 (apache/tooling-roster#59): a row read back before the kind of body was kept is given the kind its
summary names, said as a summary says it now, so that the next catch-up matches it against decisions about that
kind; a row whose summary names none keeps none."""

from __future__ import annotations

from typing import TYPE_CHECKING

import alembic.command
import sqlalchemy

from app import db

if TYPE_CHECKING:
    import pathlib

SUMMARIES = (
    "Community Development no longer listed as a additional-office",
    "Community Development listed as a board-committee",
    "chair jmclean to tison",
    "Open Source Program Office (OSPO) listed",
    "Kununu listed as a starship",
)


def _migrated(path: pathlib.Path) -> list[tuple[str, str | None]]:
    alembic.command.upgrade(db.alembic_config(path), "0007")
    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        for summary in SUMMARIES:
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO rosterreadback (body_id, body_name, change, summary, decision_says_who, checked, at)"
                    " VALUES ('comdev', 'Community Development', 'ended', :summary, 0, 1, '2026-12-02 04:15:00')"
                ),
                {"summary": summary},
            )
    alembic.command.upgrade(db.alembic_config(path), "0008")
    with engine.connect() as connection:
        rows = connection.execute(sqlalchemy.text("SELECT summary, body_kind FROM rosterreadback ORDER BY id")).all()
    engine.dispose()
    return [(summary, kind) for summary, kind in rows]


def test_a_row_is_given_the_kind_its_summary_names_and_said_as_now(tmp_path) -> None:
    assert _migrated(tmp_path / "roster.db") == [
        ("Community Development no longer listed as an additional office", "additional-office"),
        ("Community Development listed as a board committee", "board-committee"),
        ("chair jmclean to tison", None),
        ("Open Source Program Office (OSPO) listed", None),
        ("Kununu listed as a starship", None),
    ]
