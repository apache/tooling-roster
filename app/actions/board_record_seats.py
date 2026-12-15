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

"""The board records feed's words for an appointment: the office a seat on the board is filed under,
and the verbs that fill or leave an office. See [docs/board-records-feed.md](../../docs/board-records-feed.md).

`app.actions.authored_record` writes them and the roster reads them, through
`app.actions.board_record_client`. Apart from the action verbs (`app.actions.board_record_vocabulary`)
because no part of the minutes reading imports these: a change here cannot move the reading, and so
does not re-run the corpus job that a change to the verbs does.
"""

from __future__ import annotations

from typing import Final

from app import slugs

DIRECTOR_SEATS: Final[str] = slugs.slugify_committee("Directors")
"""The office a seat on the board is filed under, as `minutes_index` files it - so the authored and
derived readings of one meeting name the same office."""

APPOINTED: Final[str] = "appointed"
RESIGNED: Final[str] = "resigned"
SEATING: Final[frozenset[str]] = frozenset({APPOINTED, "reappointed"})
"""The appointment verbs that put somebody into an office, as the feed spells them."""
