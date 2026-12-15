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

"""the record, its history and changes, and what was read back

Revision ID: 0002
Revises: 0001

The tables BAT core's database held for the roster until now, in the shapes they had there at its revision
0039: `rosterbody`, `rosterlayout`, `rosterevent`, `rosterchange` with its provenance, and
`rosterreadback`. `changecursor` is where each of the roster's own consumers of its changes has got - the
notices - which BAT core's `rostercursor` held beside the directory's place. They start empty; the next
revision fills them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

import app.db.engine

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TEXT = sqlmodel.sql.sqltypes.AutoString


def _at(name: str = "at") -> sa.Column:
    return sa.Column(name, app.db.engine.UTCDateTime(timezone=True), nullable=False)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "rosterbody",
        sa.Column("id", _TEXT(), nullable=False),
        sa.Column("kind", _TEXT(), nullable=False),
        sa.Column("current", sa.Boolean(), nullable=False),
        sa.Column("document", sa.JSON(), nullable=False),
        _at("updated_at"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rosterbody")),
    )
    op.create_index(op.f("ix_rosterbody_current"), "rosterbody", ["current"], unique=False)
    op.create_index(op.f("ix_rosterbody_kind"), "rosterbody", ["kind"], unique=False)
    op.create_table(
        "rosterlayout",
        sa.Column("name", _TEXT(), nullable=False),
        sa.Column("layout", sa.JSON(), nullable=False),
        _at("read_at"),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_rosterlayout")),
    )
    op.create_table(
        "rosterevent",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("body_id", _TEXT(), nullable=False),
        sa.Column("source", _TEXT(), nullable=False),
        sa.Column("by", _TEXT(), nullable=True),
        sa.Column("publication", _TEXT(), nullable=True),
        sa.Column("summary", _TEXT(), nullable=False),
        sa.Column("vote", _TEXT(), nullable=True),
        _at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rosterevent")),
    )
    op.create_index(op.f("ix_rosterevent_body_id"), "rosterevent", ["body_id"], unique=False)
    op.create_table(
        "rosterchange",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("body_id", _TEXT(), nullable=False),
        sa.Column("body_kind", _TEXT(), nullable=False),
        sa.Column("body_name", _TEXT(), nullable=False),
        sa.Column("change", _TEXT(), nullable=False),
        sa.Column("uid", _TEXT(), nullable=True),
        sa.Column("detail", _TEXT(), nullable=True),
        sa.Column("source", _TEXT(), nullable=True),
        sa.Column("by", _TEXT(), nullable=True),
        sa.Column("publication", _TEXT(), nullable=True),
        sa.Column("vote", _TEXT(), nullable=True),
        _at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rosterchange")),
    )
    op.create_index(op.f("ix_rosterchange_body_id"), "rosterchange", ["body_id"], unique=False)
    op.create_table(
        "rosterreadback",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("body_id", _TEXT(), nullable=False),
        sa.Column("body_name", _TEXT(), nullable=False),
        sa.Column("change", _TEXT(), nullable=False),
        sa.Column("summary", _TEXT(), nullable=False),
        sa.Column("was", _TEXT(), nullable=True),
        sa.Column("now", _TEXT(), nullable=True),
        sa.Column("decision_id", sa.Integer(), nullable=True),
        sa.Column("decision_title", _TEXT(), nullable=True),
        sa.Column("decision_agenda", _TEXT(), nullable=True),
        sa.Column("decision_says_who", sa.Boolean(), nullable=False),
        sa.Column("checked", sa.Boolean(), nullable=False),
        _at(),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_rosterreadback")),
    )
    op.create_index(op.f("ix_rosterreadback_body_id"), "rosterreadback", ["body_id"], unique=False)
    op.create_table(
        "changecursor",
        sa.Column("consumer", _TEXT(), nullable=False),
        sa.Column("applied_through", sa.Integer(), nullable=False),
        sa.Column("stopped_at", sa.Integer(), nullable=True),
        sa.Column("detail", _TEXT(), nullable=True),
        _at(),
        sa.PrimaryKeyConstraint("consumer", name=op.f("pk_changecursor")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("changecursor")
    op.drop_index(op.f("ix_rosterreadback_body_id"), table_name="rosterreadback")
    op.drop_table("rosterreadback")
    op.drop_index(op.f("ix_rosterchange_body_id"), table_name="rosterchange")
    op.drop_table("rosterchange")
    op.drop_index(op.f("ix_rosterevent_body_id"), table_name="rosterevent")
    op.drop_table("rosterevent")
    op.drop_table("rosterlayout")
    op.drop_index(op.f("ix_rosterbody_kind"), table_name="rosterbody")
    op.drop_index(op.f("ix_rosterbody_current"), table_name="rosterbody")
    op.drop_table("rosterbody")
