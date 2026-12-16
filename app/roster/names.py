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

"""What each body and podling that renamed is called now, and every name it went by before.

Two files say so: committee-info.yaml's `:previous_name:` for a body (the record's `former`, once the
roster is of record), and podlings.xml for a podling (`podlings.renames`). The roster reads both into
one shape, `Renamed`, whose document `{id, name, former}` is what name lookup is folded from - here,
and in BAT core from the same documents as the roster's API gives them (`aliases.fold_renamed_bodies`,
`aliases.fold_renamed_podlings`) - so the rest of BAT asks what a body is called rather than reading a
file to find out. aliases.yaml is not in it: that file is how BAT reads the record's own spellings, not
what anything was called.

The two are folded apart because they are read apart: the committees when BAT loads them, the register
when BAT loads its podlings and when a reader of the record reads it (`fold_register`). Each fold
replaces the last of its kind whole, so a rename the files unsay is forgotten.

What the minutes are read with, so nothing here reads the record or the files itself: the reading is
fingerprinted over this module (`minutes_reindex.READER_PATHS`). `GET /api/roster/names` asks
`bodies.renamed` for the bodies.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from app import aliases
from app.roster import podlings as roster_podlings

if TYPE_CHECKING:
    from collections.abc import Iterable

    from app.committee_info_file.model import CommitteeInfoYaml
    from app.roster.podlings import Podling
    from app.roster.record import Body


@dataclasses.dataclass(frozen=True)
class Renamed:
    """A body or podling that renamed: its id, the name it goes by now, and the names before it."""

    id: str
    name: str
    former: tuple[str, ...]

    def document(self) -> dict[str, object]:
        return {"id": self.id, "name": self.name, "former": list(self.former)}


def of_committee_info(ci_yaml: CommitteeInfoYaml) -> list[Renamed]:
    """The bodies committee-info.yaml says were called something else, by `:previous_name:` - the name
    each goes by now as the yaml writes it, which is not always as section 1 does."""
    return [Renamed(body_id, now, (then,)) for body_id, now, then in ci_yaml.previous_names()]


def of_record(bodies: Iterable[Body]) -> list[Renamed]:
    """The bodies the record says were called something else: each one's `former` names, oldest first."""
    return [Renamed(body.id, body.name, tuple(former.name for former in body.former)) for body in bodies if body.former]


def of_register(podlings: Iterable[Podling]) -> list[Renamed]:
    """The podlings the Incubator's register says were called something else (`podlings.renames`)."""
    return [Renamed(podling.id, now, former) for podling, now, former in roster_podlings.renames(podlings)]


def fold_bodies(bodies: Iterable[Renamed]) -> None:
    """Name lookup reads each body's former names as the body (`aliases.fold_renamed_bodies`)."""
    aliases.fold_renamed_bodies(body.document() for body in bodies)


def fold_register(podlings: list[Podling]) -> list[Podling]:
    """`podlings`, once what they say was renamed is folded into name lookup
    (`aliases.fold_renamed_podlings`): from here on a podling that renamed is one podling to every reader
    of a name. Before the record is read, never after."""
    aliases.fold_renamed_podlings(renamed.document() for renamed in of_register(podlings))
    return podlings
