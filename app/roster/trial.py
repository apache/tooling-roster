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

"""The record as the secretary's apply would leave it, for the apply to ask before it carries each
resolution out once the roster is of record (`app.committee_info_file.holdings`).

The apply writes nothing then: it publishes the meeting's record, and the roster carries it out from
the feed. What it asks first - whether the committee, office or PMC roster a change acts on is there,
and who on a PMC has a name - is asked of the files the record renders, through the renderer that
writes them, so that it is answered as the files would answer it and no second reading of the record
can disagree with the first. Each change it accepts is laid over a copy of the record and rendered
again, so a later resolution of the same meeting sees an earlier one, as it did when the apply wrote
the files in turn.

The apply asks it through `roster_client.trial`, which `tried` answers: the files' models, with every
document laid so far laid again over the record as it is then. `Trial` and `holdings` are the same
answer read in process, with no call between.
"""

from __future__ import annotations

import copy
import logging
from typing import TYPE_CHECKING, Any, Final

from app import config
from app.committee_info_file.holdings import FileHoldings
from app.roster import feed, rendering, store, working_copy

if TYPE_CHECKING:
    from app.committee_info_file.holdings import Holdings
    from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml
    from app.roster.layout import Person

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)


class Trial(FileHoldings):
    def __init__(self, roster: store.Roster, people: dict[str, Person]) -> None:
        self._roster = copy.deepcopy(roster)
        self._people = people
        super().__init__(*self._rendered())

    def _rendered(self, roster: store.Roster | None = None) -> tuple[CommitteeInfo, CommitteeInfoYaml]:
        roster = roster or self._roster
        if roster.layout is None:
            raise ValueError("the roster has never been seeded, so it cannot say what it holds")
        return rendering.render_models(roster.bodies, roster.layout, self._people)

    def lay(self, document: dict[str, Any]) -> list[str]:
        """A meeting's record, as the feed carries it, laid over the copy as the roster will lay it - and
        what the roster refuses of it, which it will refuse as well. Laid over a copy, and kept only where
        nothing was refused and nothing raised: a resolution the apply sets aside is not published, so
        the record the meeting's next resolution is asked of must not carry any part of it."""
        laid = copy.deepcopy(self._roster)
        _made, _vacated, refused = feed.apply_document(laid, document)
        if not refused:
            rendered = self._rendered(laid)
            self._roster = laid
            self.ci_text, self.ci_yaml = rendered
        return refused


async def _record(*, at_head: bool) -> store.Roster | None:
    """The record the trial is laid over, or None where it is not of record or was never seeded - see
    `holdings`."""
    if not config.get().roster.of_record:
        return None
    if at_head:
        async with store.LOCK:
            await feed.seed_if_needed()
        roster = await feed.reread()
    else:
        roster = await store.load()
    if roster.seeded:
        return roster
    _LOGGER.warning("roster: of record, but never seeded - asking the files what they hold")
    return None


async def holdings(*, at_head: bool = False) -> Holdings:
    """What the apply asks, answered as things stand: by the record once it is of record, by the files
    before then.

    `at_head` is for the apply itself, which goes on to act on the answer: the roster is seeded first if
    it never was, and an edit made round it is read back in (`feed.reread`), as a write of the roster's
    own would. Asked only to show the checklist or a preview, a record never seeded is not seeded for
    it, and the files answer instead.
    """
    roster = await _record(at_head=at_head)
    if roster is not None:
        if roster.layout is None:
            raise ValueError("the roster has never been seeded, so it cannot say what it holds")
        return Trial(roster, await rendering.named(roster.bodies, roster.layout))
    return FileHoldings(*await working_copy.get().load_ci())


async def tried(documents: list[dict[str, Any]], *, at_head: bool = False) -> dict[str, Any] | None:
    """What `roster_client.trial` answers: `documents`, each a meeting's record as the feed carries it,
    laid in turn over the record as it is now, as `Trial.lay` lays them - what the roster refuses of
    each, and the models of the two files the record renders with every one it took (`Trial`'s own). None
    where it is not of record, or was never seeded: the files are what the apply asks then.

    A document is kept where nothing of it was refused, and the files are rendered once at the end: a
    document that raises, or a rendering that does, raises out of this whole. Laid over the record as
    loaded, which nothing else holds, rather than over a copy for each document: every lay of an apply
    lays the ones before it again, and the copies were most of what an apply's lays cost. Where one is
    refused, the record is loaded again and the ones kept are laid again, so that what the refused one
    did before it was refused is not kept."""
    roster = await _record(at_head=at_head)
    if roster is None:
        return None
    refused = []
    kept: list[dict[str, Any]] = []
    for document in documents:
        _made, _vacated, not_taken = feed.apply_document(roster, document)
        refused.append(not_taken)
        if not not_taken:
            kept.append(document)
            continue
        roster = await _record(at_head=at_head)
        if roster is None:
            raise ValueError("the roster stopped being of record while a trial was laid over it")
        for taken in kept:
            feed.apply_document(roster, taken)
    layout = roster.layout
    if layout is None:
        raise ValueError("the roster has never been seeded, so it cannot say what it holds")
    ci_text, ci_yaml = rendering.render_models(roster.bodies, layout, await rendering.named(roster.bodies, layout))
    return {
        "refused": refused,
        "committee_info": ci_text.model_dump(mode="json"),
        "committee_info_yaml": ci_yaml.model_dump(mode="json"),
    }
