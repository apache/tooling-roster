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
"""A roster.db copied from BAT (docs/roster.md, "Its database"): at revision 0005 or later it is at head here, and one
copied before 0005 - the record without the roster's place in the board records feed, which BAT's 0005 copied - is
refused, since its next catch-up would apply every publication again over the record."""

from __future__ import annotations

from typing import TYPE_CHECKING

import alembic.command
import pytest
import sqlalchemy

from app import db

if TYPE_CHECKING:
    import pathlib


def _at_0004(path: pathlib.Path, *, record: bool, place: bool) -> pathlib.Path:
    """A database at revision 0004, as BAT's roster.db was before its 0005: with a body of the record, and with the
    roster's place in the feed, where asked."""
    alembic.command.upgrade(db.alembic_config(path), "0004")
    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    with engine.begin() as connection:
        if record:
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO rosterbody (id, kind, current, document, updated_at)"
                    " VALUES ('arbustum', 'pmc', 1, '{}', '2025-06-01 00:00:00')"
                )
            )
        if place:
            connection.execute(
                sqlalchemy.text(
                    "INSERT INTO feedconsumption (consumer, agenda_id, sequence, state, detail, ran_at)"
                    " VALUES ('roster', '2025-05-21', 1, 'applied', NULL, '2025-06-01 00:00:00')"
                )
            )
    engine.dispose()
    return path


def test_a_record_copied_without_its_place_in_the_feed_is_refused(tmp_path) -> None:
    path = _at_0004(tmp_path / "roster.db", record=True, place=False)

    with pytest.raises(RuntimeError, match="copy it from BAT at 0005 or later"):
        alembic.command.upgrade(db.alembic_config(path), "head")


@pytest.mark.parametrize(("record", "place"), [(False, False), (True, True)], ids=["new", "copied whole"])
def test_a_new_database_and_one_copied_whole_reach_head(tmp_path, record: bool, place: bool) -> None:
    path = _at_0004(tmp_path / "roster.db", record=record, place=place)

    alembic.command.upgrade(db.alembic_config(path), "head")

    engine = sqlalchemy.create_engine(f"sqlite:///{path}")
    with engine.connect() as connection:
        assert connection.execute(sqlalchemy.text("SELECT version_num FROM alembic_version")).scalar() == "0009"
    engine.dispose()
