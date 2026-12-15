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

"""the rows BAT core's database held for the roster, copied

Revision ID: 0003
Revises: 0002

In BAT (apache/tooling-agenda), this revision copied every row of the tables revision 0002 created, and the place of
every consumer but the directory in `rostercursor`, from BAT core's database into the roster's own. The roster's database here starts as a copy of the one BAT made, at
this revision or later (apache/tooling-migration#8), so there is nothing to copy: a database made here is new, and
starts empty. The revision is kept so that a copied database is at head.
"""

from collections.abc import Sequence

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""


def downgrade() -> None:
    """Downgrade schema."""
    # the way down passes 0002, which drops the record, its history and its changes
    raise RuntimeError("roster: revision 0003 cannot be undone - restore roster.db from a backup instead")
