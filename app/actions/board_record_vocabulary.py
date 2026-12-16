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

"""The board records feed's action verbs: what a published document spells an action as. See
[docs/board-records-feed.md](../../docs/board-records-feed.md).

They are the document's, not the reading's: `app.models.board_actions` writes them and the roster reads
them, through `app.actions.board_record_client`, which is the one module of BAT core the roster may
import. Here rather than in the client because the minutes reading is built from them too, and a module
the reading is built from is watched by the corpus job: every change to the client would re-read the
whole record. The words for an appointment are in `app.actions.board_record_seats`, which the reading
does not import.
"""

from __future__ import annotations

from typing import Final

ESTABLISH: Final[str] = "establish"
TERMINATE: Final[str] = "terminate"
RENAME: Final[str] = "rename"
CHAIR: Final[str] = "chair"
ESTABLISH_OFFICE: Final[str] = "establish-office"
TERMINATE_OFFICE: Final[str] = "terminate-office"

VERBS: Final[frozenset[str]] = frozenset({ESTABLISH, TERMINATE, RENAME, CHAIR, ESTABLISH_OFFICE, TERMINATE_OFFICE})
"""The four verbs 1.0 defines, and the two 1.5 adds for an office. A further one is a minor bump and a new file."""
