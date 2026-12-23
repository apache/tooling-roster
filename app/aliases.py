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

from __future__ import annotations

import collections
import dataclasses
import logging
import os
import re
from itertools import chain
from typing import TYPE_CHECKING, Any, Final, Self

import pydantic
import yaml

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

_LOGGER = logging.getLogger(__name__)

# How the record writes the officer holding a portfolio, rather than the portfolio: "VP of
# Brand Management", "V.P. of JCP", "VP, Data Privacy". Anchored, so a name that merely
# contains the letters is untouched.
OFFICER_PREFIX: Final = r"V\.?P\.?(?:\s+of)?[,:]?\s+"
"""How the record writes an office's prefix: "VP, Legal Affairs", "V.P. of Brand Management".

A fragment rather than a pattern, because it is matched two ways - anchored here, to strip it off
a name, and mid-title in the minutes index, to find an office named inside a resolution's title."""

_RE_OFFICER_PREFIX: Final = re.compile(rf"^{OFFICER_PREFIX}", re.IGNORECASE)

# The 2002-09-18 minutes head every committee report "PMC: PHP Project", "PMC: XML Project", and
# so on through nine of them - the only meeting that does. Read as names, that one evening gave
# nine projects a second identity apiece.
_RE_PMC_PREFIX: Final = re.compile(r"^PMC:\s+", re.IGNORECASE)

_ALIASES_FILE: Final = os.path.join(os.path.dirname(__file__), "models/data/aliases.yaml")


def _lookup_key(name: str) -> str:
    """A name with what the record puts in front of it taken off, ready to be looked up.

    Both sides of a lookup pass through this, so a name stored as an alias and a name being
    resolved are shortened the same way.
    """
    return _RE_PMC_PREFIX.sub("", _RE_OFFICER_PREFIX.sub("", name.strip()))


class _UniqueKeyLoader(yaml.SafeLoader):
    """A YAML loader that refuses a repeated key rather than keeping the last one.

    The default keeps the last silently, which for this file means the names under the earlier
    entry resolve to nothing and the body they were meant to fold in keeps its own page. It is
    invisible in the diff - both entries are right there, and both look like they count.
    """

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:  # type: ignore[override]
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                raise ValueError(f"aliases.yaml lists '{key}' more than once, so only the last would count")
            seen.add(key)
        return super().construct_mapping(node, deep)


_ALIASES: CommitteeAliases | None = None


class CommitteeAliases(pydantic.BaseModel):
    committees: dict[str, str | list[str]]
    offices: dict[str, str | list[str]]
    tlps: dict[str, str | list[str]]
    _aliases: dict[str, str] = pydantic.PrivateAttr(default_factory=dict)
    # What committee-info.yaml says a body used to be called, replaced whole on every reload.
    #
    # Kept apart from the names read out of the file so that a reload cannot accumulate: the
    # Foundation may unsay a rename, and folding it into `_aliases` would leave the old answer
    # behind with nothing to remove it.
    _renamed: dict[str, str] = pydantic.PrivateAttr(default_factory=dict)
    # What podlings.xml says a podling was filed under before, as the roster reads it - kept apart
    # for the same reason, and below both: the Incubator's file is the furthest from the record.
    _podling_names: dict[str, str] = pydantic.PrivateAttr(default_factory=dict)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        for k, v in (self.committees | self.offices | self.tlps).items():
            for alias in [v] if isinstance(v, str) else v:
                # Shortened the way a name being looked up is, which is the whole point: a
                # lookup takes "VP of" off before it matches, so an alias stored with one could
                # never be found - a dead entry that reads in the file exactly like a live one.
                # Storing the shortened form is what makes the two sides meet.
                self._aliases[_lookup_key(alias).casefold()] = k

    @pydantic.model_validator(mode="after")
    def _no_body_listed_twice(self) -> Self:
        """A body may be listed once, in one section.

        Listing it twice costs an entry and says nothing: YAML keeps the last mapping for a
        repeated key, and merging the three sections keeps the last of those - so the names under
        the entry that lost resolve to nothing, and the body they were meant to fold in keeps a
        page of its own. That is how "Security Team" quietly became two committees.
        """
        counted = collections.Counter(chain(self.committees, self.offices, self.tlps))
        listed_twice = sorted(name for name, times in counted.items() if times > 1)
        if listed_twice:
            raise ValueError(f"aliases.yaml lists these in more than one section: {listed_twice}")
        return self

    def get_canonical_name(self, name: str) -> str:
        """The canonical id for a committee or office name, however the record wrote it.

        The minutes are 27 years of human typing, so the name is normalised before it is looked
        up. Each of these cost a committee a second id, a second page, and half of its history:

        - case, since "Web Services" and "Web services" are one committee;
        - surrounding whitespace, since "Chairman " is the Board Chair;
        - the title of the person rather than the office - "V.P. of Legal Affairs" is the Legal
          Affairs committee, and the record writes that prefix five different ways;
        - "PMC:" ahead of the project, which one meeting in 2002 puts on all nine of its reports.
        """
        clean_name = _lookup_key(name)

        # The file first, then what the Foundation has recorded since: an entry here quotes the
        # sentence that settles it and is pinned by a test, so an upstream edit adds a reading
        # rather than replacing one. `fold_previous_names` says so where the two disagree.
        key = clean_name.casefold()
        if key in self._aliases:
            return self._aliases[key]
        if key in self._renamed:
            return self._renamed[key]
        if key not in self._podling_names:
            return clean_name
        # The name now is looked up when the old one is, not when the register was folded: the
        # committees and the podlings load side by side, and either may be first.
        now = _lookup_key(self._podling_names[key])
        return self._aliases.get(now.casefold()) or self._renamed.get(now.casefold()) or now

    def fold_previous_names(self, renamed: Iterable[tuple[str, str, str]]) -> None:
        """Take committee-info.yaml's `:previous_name:` entries as further spellings of a body.

        The old name is pointed at whatever the current one already resolves to, so a body the
        file has an entry for keeps its id rather than gaining committee-info.yaml's - which is a
        different id for nine bodies, `climate` against `openclimateworkbench` among them.
        """
        # Imported here rather than at the top: `slugs` imports this module, and the identity two
        # names share is the id it derives from them, so asking it is the only way to compare like
        # with like - 'polygene' the id against "Polygene" the name is not a disagreement.
        from app import slugs

        self._renamed = {}
        slugs.slugify_committee.cache_clear()

        folded: dict[str, str] = {}
        for cttee_id, current, previous in renamed:
            was, now = _lookup_key(previous).casefold(), _lookup_key(current).casefold()
            if not was or was == now:
                continue

            target = self.get_canonical_name(current)
            settled = self._aliases.get(was)
            if settled is not None and slugs.slugify_committee(settled) != slugs.slugify_committee(target):
                _LOGGER.warning(
                    "committee-info.yaml says id '%s' (%s) was '%s', where aliases.yaml reads that"
                    " name as '%s'; keeping aliases.yaml's reading",
                    cttee_id,
                    current,
                    previous,
                    settled,
                )
                continue

            folded[was] = target

        self._renamed = folded
        # What was answered before this ran was answered without these names.
        slugs.slugify_committee.cache_clear()

    def fold_podling_names(self, renamed: Iterable[tuple[str, str]]) -> None:
        """Take `(the name then, the name now)` from podlings.xml (`roster.podlings.renamed`) as
        further spellings of a podling.

        Below aliases.yaml and committee-info.yaml (`get_canonical_name`): a name either of them reads
        is read as they read it, and said where podlings.xml would read it as something else.
        """
        from app import slugs

        folded: dict[str, str] = {}
        for previous, current in renamed:
            was, now = _lookup_key(previous).casefold(), _lookup_key(current).casefold()
            if not was or was == now:
                continue
            settled = self._aliases.get(was)
            if settled is not None and slugs.slugify_committee(settled) != slugs.slugify_committee(current):
                _LOGGER.warning(
                    "podlings.xml says '%s' is '%s' now, where aliases.yaml reads it as '%s'; keeping theirs",
                    previous,
                    current,
                    settled,
                )
            folded[was] = current

        self._podling_names = folded
        slugs.slugify_committee.cache_clear()

    def folds(self) -> Folds:
        return Folds(renamed=dict(self._renamed), podling_names=dict(self._podling_names))

    def restore(self, folds: Folds) -> None:
        from app import slugs

        self._renamed = dict(folds.renamed)
        self._podling_names = dict(folds.podling_names)
        slugs.slugify_committee.cache_clear()


@dataclasses.dataclass(frozen=True)
class Folds:
    """What committee-info.yaml and podlings.xml have added to the names this process reads: the one
    part of name lookup that is not aliases.yaml, and so the part a worker process has to be handed
    (`fold_into_worker`), since it imports the module afresh."""

    renamed: dict[str, str]
    podling_names: dict[str, str]


def _get() -> CommitteeAliases:
    global _ALIASES

    if _ALIASES is None:
        with open(_ALIASES_FILE) as f:
            data = _UniqueKeyLoader(f).get_single_data()
        _ALIASES = CommitteeAliases.model_validate(data)

    return _ALIASES


def table() -> dict[str, dict[str, str | list[str]]]:
    """aliases.yaml as it is read, `{committees, offices, tlps}`, each id with its name or names - what
    `GET /api/roster/aliases` answers, so that BAT and the directory read the names this file gives without a
    copy of their own. The file alone: what committee-info.yaml and podlings.xml fold in is not in it."""
    return _get().model_dump(include={"committees", "offices", "tlps"})


def fold_previous_names(renamed: Iterable[tuple[str, str, str]]) -> None:
    """Take `(id, the name now, the name then)` from committee-info.yaml as further spellings.

    Called through `fold_renamed_bodies` alone, when the committees are loaded, which is also when that
    file has changed under a running instance - `pubsub` updates it and reloads them. So a rename the
    Foundation records reaches every page without a restart, and `slugs.slugify_committee` is asked to
    forget what it answered before this ran.
    """
    _get().fold_previous_names(renamed)


def fold_renamed_bodies(renamed: Iterable[Mapping[str, Any]]) -> None:
    """Name lookup reads each body's former names as the body (`fold_previous_names`): `renamed` as the
    roster writes what was renamed, `{id, name, former}` - `GET /api/roster/bodies`' `renamed`, or
    `roster.names.Renamed.document()`. Done before anything derives an id from a name: a renamed body
    keeps the id its earlier name resolves to, so its history stays one body's rather than stopping at
    the rename."""
    fold_previous_names([(body["id"], body["name"], then) for body in renamed for then in body["former"]])


def canonical_id_for_committee_or_office(name: str) -> str:
    """
    Returns a canonical name for the given committee or office name.

    The name might refer to either the name or the committee / office or the title of the person
    holding the office or chairing the committee.

    E.g.:
      - VP of Brand Management -> brand
      - Brand Management -> brand
      - Web Services -> ws

    If no canonical name is known for the given name, return the name itself.

    Note: the returned id still needs to be sluggified to be useful as identifier. This method should not be used
          directly, please refer to slugs.slugify_committee which will return a stable identifier for a
          committee / office.
    """

    return _get().get_canonical_name(name)


def fold_podling_names(renamed: Iterable[tuple[str, str]]) -> None:
    """Take `(the name then, the name now)` from podlings.xml as further spellings of a podling.

    Called through `fold_renamed_podlings` alone, wherever the register is read for the record - when
    BAT loads its podlings, before a publish or a re-index, and by each script that reads the published
    minutes - so the record reads a renamed podling as one podling wherever it is read.
    """
    _get().fold_podling_names(renamed)


def fold_renamed_podlings(renamed: Iterable[Mapping[str, Any]]) -> None:
    """From here on a podling that renamed is one podling to every reader of a name
    (`fold_podling_names`): `renamed` as the roster writes what was renamed, `{name, former}` and perhaps an
    `id` - a podling's `renamed` in `GET /api/roster/podlings`, or `roster.names.Renamed.document()`."""
    fold_podling_names([(then, podling["name"]) for podling in renamed for then in podling["former"]])


def folds() -> Folds:
    """What this process has folded in from committee-info.yaml and podlings.xml."""
    return _get().folds()


def fold_into_worker(folds: Folds) -> None:
    """A worker process's initializer: the parent's folds, which a worker that imports this module
    afresh would otherwise not have - and would read every renamed body as two (`process_pool`)."""
    _get().restore(folds)
