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
"""the kind of body a readback is about

Revision ID: 0008
Revises: 0007

`rosterreadback.body_kind`: the kind of body an edit read back from committee-info is about, which a decision must
be about too (apache/tooling-roster#59). A row kept before it is given the kind its summary names, where it names
one - "listed as a board-committee" - and that summary is said as a summary is now: "listed as a board committee".
A row whose summary names none keeps none, and any decision of the change's kind may carry it. The roster's next
catch-up matches every row of the last year again (`app.roster.readback.check_again`).
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# each kind as the summaries named it, and as they name it now (`app.roster.readback._A`), as of this revision
_A = {
    "pmc": "a PMC",
    "board-committee": "a board committee",
    "presidents-committee": "a President's committee",
    "executive-office": "an executive office",
    "additional-office": "an additional office",
}
_NAMED = re.compile(r"^(?P<said>.* listed as )a (?P<kind>[a-z-]+)$")


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("rosterreadback") as batch:
        batch.add_column(sa.Column("body_kind", sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    connection = op.get_bind()
    for row_id, summary in connection.execute(sa.text("SELECT id, summary FROM rosterreadback")).all():
        named = _NAMED.match(summary)
        if named is None or named["kind"] not in _A:
            continue
        connection.execute(
            sa.text("UPDATE rosterreadback SET body_kind = :kind, summary = :summary WHERE id = :id"),
            {"kind": named["kind"], "summary": named["said"] + _A[named["kind"]], "id": row_id},
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("rosterreadback") as batch:
        batch.drop_column("body_kind")
