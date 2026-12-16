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

"""the roster's place in the board records feed, copied from BAT core's database

Revision ID: 0005
Revises: 0004

In BAT (apache/tooling-agenda), this revision copied the roster's rows of `feedconsumption` from BAT core's database
into the roster's own. The roster's database here starts as a copy of the one BAT made, at
this revision or later (apache/tooling-migration#8), so there is nothing to copy: a database made here is new, and
starts empty. The revision is kept so that a copied database is at head.

A database copied from BAT before this revision has the record and not the roster's place in the feed, which BAT
copied here: its next catch-up would apply every publication there has been over the record - an old chair over a
newer one. Such a database is refused: copy roster.db from BAT at this revision or later.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    connection = op.get_bind()
    has_a_record = connection.execute(sa.text("SELECT 1 FROM rosterbody LIMIT 1")).first() is not None
    has_a_place = (
        connection.execute(sa.text("SELECT 1 FROM feedconsumption WHERE consumer = 'roster' LIMIT 1")).first()
        is not None
    )
    if has_a_record and not has_a_place:
        raise RuntimeError(
            "roster: this roster.db has the record and not its place in the board records feed - it was copied from"
            " BAT before BAT's revision 0005, and would apply every publication again: copy it from BAT at 0005 or later"
        )


def downgrade() -> None:
    """Downgrade schema."""
    # the way down passes 0004, which drops the roster's place in the board records feed
    raise RuntimeError("roster: revision 0005 cannot be undone - restore roster.db from a backup instead")
