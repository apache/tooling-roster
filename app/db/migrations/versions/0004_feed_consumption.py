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
"""the roster's place in the board records feed

Revision ID: 0004
Revises: 0003

`feedconsumption`, what the roster made of each publication of the board records feed, in the shape BAT
core's revision 0028 gave it and has kept since. BAT core held it for the roster until series PR 8c of
apache/tooling-migration#5. It starts empty; the next revision fills it.

Apart from the copy, as 0002 is from 0003: SQLite commits a table's creation at once, so a copy in the same
revision that failed would leave the table made and the revision not, and every later start would stop at
creating it again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

import app.db.engine

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TEXT = sqlmodel.sql.sqltypes.AutoString


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "feedconsumption",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("consumer", _TEXT(), nullable=False),
        sa.Column("agenda_id", _TEXT(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column(
            "state", sa.Enum("APPLIED", "FAILED", "SKIPPED", "SUPERSEDED", name="consumptionstate"), nullable=False
        ),
        sa.Column("detail", _TEXT(), nullable=True),
        sa.Column("ran_at", app.db.engine.UTCDateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_feedconsumption")),
    )
    op.create_index(op.f("ix_feedconsumption_agenda_id"), "feedconsumption", ["agenda_id"], unique=False)
    op.create_index(op.f("ix_feedconsumption_consumer"), "feedconsumption", ["consumer"], unique=False)
    op.create_index(
        op.f("ix_feedconsumption_consumer_agenda_id_sequence"),
        "feedconsumption",
        ["consumer", "agenda_id", "sequence"],
        unique=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_feedconsumption_consumer_agenda_id_sequence"), table_name="feedconsumption")
    op.drop_index(op.f("ix_feedconsumption_consumer"), table_name="feedconsumption")
    op.drop_index(op.f("ix_feedconsumption_agenda_id"), table_name="feedconsumption")
    op.drop_table("feedconsumption")
