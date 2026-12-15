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

"""membership history from older sources

Revision ID: 0007
Revises: 0006

`rosterhistory`: who joined and who left a body before the change log began, as an older source has it, and
`rosterhistorycoverage`: from when to when each source's history of a body's role is whole
(apache/tooling-migration#37). Both start empty: the backfills fill them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

import app.db.engine

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "rosterhistory",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("body_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("role", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("change", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("uid", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("on", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("after", app.db.engine.UTCDateTime(timezone=True), nullable=True),
        sa.Column("by", app.db.engine.UTCDateTime(timezone=True), nullable=False),
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("evidence", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rosterhistory")),
    )
    op.create_index(op.f("ix_rosterhistory_body_id"), "rosterhistory", ["body_id"], unique=False)
    op.create_table(
        "rosterhistorycoverage",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("body_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("role", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("covered_from", app.db.engine.UTCDateTime(timezone=True), nullable=False),
        sa.Column("covered_until", app.db.engine.UTCDateTime(timezone=True), nullable=False),
        sa.Column("gaps", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rosterhistorycoverage")),
    )
    op.create_index(
        op.f("ix_rosterhistorycoverage_body_id_role_source"),
        "rosterhistorycoverage",
        ["body_id", "role", "source"],
        unique=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_rosterhistorycoverage_body_id_role_source"), table_name="rosterhistorycoverage")
    op.drop_table("rosterhistorycoverage")
    op.drop_index(op.f("ix_rosterhistory_body_id"), table_name="rosterhistory")
    op.drop_table("rosterhistory")
