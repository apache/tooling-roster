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
"""the banner an admin sets for every page, and the read-only switch that goes with it

Revision ID: 0009
Revises: 0008

`systembanner` holds one row each time an admin sets the banner; the newest is in force (`app.read_only`). It starts
empty: no banner, and the roster writable.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

import app.db.engine

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TEXT = sqlmodel.sql.sqltypes.AutoString
_TIME = app.db.engine.UTCDateTime


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "systembanner",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("message", _TEXT(), nullable=False),
        sa.Column("read_only", sa.Boolean(), nullable=False),
        sa.Column("set_by", _TEXT(), nullable=False),
        sa.Column("set_at", _TIME(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_systembanner")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("systembanner")
