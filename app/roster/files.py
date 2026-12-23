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

"""committee-info.txt and .yaml as the roster renders them: compared with the working copy while the
files are of record, and committed once the record is.

The comparison is the flip's gate in production. While the files are of record it runs daily and
says where the record, rendered, is not the file - a fact the record is missing, a decision it has
not heard of, or a hand edit to the file that went round it. Empty for long enough, and over the
file's history (`scripts/check-roster-round-trip.py`), is what turning `roster.of_record` on waits
for.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import logging
from typing import TYPE_CHECKING, Final

from app import config, line_diff, read_only
from app.roster import committee_info, rendering, store, working_copy
from app.roster.working_copy import File

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Iterable

    from app.roster.store import Roster

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

ROUND_TRIP_FILES: Final = (File.CI_TXT.name, File.CI_YAML.name)
"""The files the round trip reads and renders, by the names `Drift.differences` keys them with."""

PREVIEW_LINES: Final[int] = 40
"""How much of each file's diff the server status page shows; the rest is served on asking."""


@dataclasses.dataclass(frozen=True)
class Drift:
    checked_at: datetime.datetime
    differences: dict[str, list[str]]
    """The whole diff per file, working copy to rendered record, for each file that differs - never empty
    for a file that is listed (`_differences`). Kept rather than computed again on asking, which would read
    a working copy and a record that may both have moved since the check. A newer check still replaces it,
    so a page asking for the full diff names the check it shows, and is refused one from another."""
    gaps: list[str] = dataclasses.field(default_factory=list)
    """What the layout made up for that the record does not hold - `committee_info.gaps`."""
    missing_people: list[str] = dataclasses.field(default_factory=list)
    """The gaps that are a chair, an officer or a member - `committee_info.missing_people`."""
    additions: list[str] = dataclasses.field(default_factory=list)
    """What the record writes that the yaml does not say yet, one line a key and value: `will add :established
    2009-11 for brand, comdev`. Every key the record adds, since `differences` leaves them all out: it is about
    the files coming back (`rendering.additions`)."""

    @property
    def none(self) -> bool:
        return not self.differences and not self.gaps


@dataclasses.dataclass
class _Status:
    last: Drift | None = None
    """The last round trip, for the server status page."""


_STATUS: Final = _Status()


def last_drift() -> Drift | None:
    return _STATUS.last


async def rendered(roster: Roster) -> dict[File, str]:
    if roster.layout is None:
        raise ValueError("the roster has never been seeded, so there is nothing to render it with")
    people = await rendering.named(roster.bodies, roster.layout)
    return {
        File.CI_TXT: rendering.render_txt(
            roster.bodies, roster.layout, people, with_reporting=config.get().roster.reporting_section
        ),
        File.CI_YAML: rendering.render_yaml(roster.bodies, roster.layout),
    }


def _working_copy(file: File) -> str:
    path = working_copy.get().path(file)
    return path.read_text(encoding="utf-8") if path.exists() else ""


def yaml_text() -> str | None:
    """committee-info.yaml as the working copy has it, for what lies between its sections - or None
    where there is none, and the yaml is then rendered as one dump."""
    path = working_copy.get().path(File.CI_YAML)
    return path.read_text(encoding="utf-8") if path.exists() else None


_HEADERS: Final = ("working copy", "record")


def _differences(texts: dict[File, str]) -> dict[str, list[str]]:
    """The texts are compared whole and diffed by `splitlines`, which reads `\\r\\n` as `\\n` and drops a
    final newline: a file that differs in nothing else gets a line saying so rather than an empty diff."""
    differences: dict[str, list[str]] = {}
    for file, text in texts.items():
        current = _working_copy(file)
        if text != current:
            diff = list(line_diff.unified_diff(current.splitlines(), text.splitlines(), *_HEADERS, lineterm=""))
            differences[file.name] = diff or [
                f"--- {_HEADERS[0]}",
                f"+++ {_HEADERS[1]}",
                "(the files differ only in line endings or the final newline)",
            ]
    return differences


async def differences(roster: Roster) -> dict[str, list[str]]:
    """Where the stored record, rendered, is not the working copy."""
    return _differences(await rendered(roster))


async def round_trip() -> Drift:
    """Today's files, read into the record and rendered back: the flip's gate, in production.

    A fresh reading rather than the stored record, which has heard of changes the files have not and
    the other way round - this asks only whether the record can carry what the file says. Empty, day
    after day, and over the file's history (`scripts/check-roster-round-trip.py`), is what turning
    `roster.of_record` on waits for.
    """
    ci_text, ci_yaml = await working_copy.get().load_ci()
    bodies, layout = committee_info.read(ci_text, ci_yaml, yaml_text())
    texts = {
        File.CI_TXT: rendering.render_txt(bodies, layout, with_reporting=config.get().roster.reporting_section),
        File.CI_YAML: rendering.render_yaml(bodies, layout, with_additions=False),
    }
    drift = Drift(
        checked_at=datetime.datetime.now(datetime.UTC),
        differences=_differences(texts),
        gaps=committee_info.gaps(bodies, layout),
        missing_people=committee_info.missing_people(bodies, layout),
        additions=[
            f"will add {key} {value} for {', '.join(ids)}"
            for (key, value), ids in rendering.additions(bodies, layout).items()
        ],
    )
    _STATUS.last = drift
    if not drift.none:
        _LOGGER.warning(
            "roster: the files do not round-trip - %s file(s) differ, %s gap(s)",
            len(drift.differences),
            len(drift.gaps),
        )
    return drift


async def commit(roster: Roster, message: str) -> list[str]:
    """Commit whichever of the two files the record now renders differently, and say which.

    Never over an edit made round the roster that it could not read back: the commit is the record
    rendered whole, so it would take that edit out (`UncarriedError`).

    BAT's own roster is not reloaded here: the commit is a commit of committee-info like any other,
    and the pubsub listener reloads the roster for it - from the record, once it is of record.

    Raises `ReadOnlyError` while the roster is read-only, and commits nothing: the backstop under every commit.
    """
    await read_only.refuse_to_write()
    changed = {file: text for file, text in (await rendered(roster)).items() if text != _working_copy(file)}
    if changed:
        if roster.uncarried:
            raise UncarriedError(roster.uncarried)
        await working_copy.get().commit(changed, message)
    return [file.name for file in changed]


class NotCommittedError(Exception):
    """committee-info could not be committed: svn refused it, or could not be reached."""


class OutOfDateError(NotCommittedError):
    """svn refused the commit as out of date: committee-info was committed to after `for_update` brought it
    to head, and before the roster's commit. Made again from the start, the write reads that commit back."""


class UncarriedError(NotCommittedError):
    """committee-info says something, committed round the roster, that the record cannot read back - and a
    commit of the record would take it out. Nothing is committed until the file is put right in svn."""

    def __init__(self, uncarried: dict[str, list[str]]) -> None:
        name, lines = next(iter(uncarried.items()))
        more = sum(len(each) for each in uncarried.values()) - 1
        super().__init__(
            f"{name} has {'lines' if more else 'a line'} the roster cannot read, which its commit would take out: "
            f"'{lines[0].strip()}'" + (f" and {more} more" if more else "")
        )


async def again_if_out_of_date[T](write: Callable[[], Awaitable[T]]) -> T:
    """`write` - a `for_update` and the save inside it - made once more from the start where svn refused its
    commit as out of date: the files brought to their new head, the commit that landed under the first try
    read back, and the change made on top of it, or refused where it no longer applies. Nothing was saved
    by the first. A second refusal is raised."""
    try:
        return await write()
    except OutOfDateError as ex:
        _LOGGER.warning("roster: committee-info was committed to under a write, making it again: %s", ex)
    return await write()


async def sync(roster: Roster, message: str) -> list[str]:
    """Once the record is of record, commit whatever it renders differently from the working copy.

    Asked of the rendering rather than of a change, so whatever is owed - section 2 leaving the file,
    say - goes with the next write. Nothing while the files are of record. Raises `NotCommittedError`
    where the commit fails, which is the one failure that leaves the files as they were: as
    `OutOfDateError` where svn refused it as out of date, and as `UncarriedError` where it was not tried.
    """
    if not config.get().roster.of_record:
        return []
    try:
        return await commit(roster, message)
    except NotCommittedError, read_only.ReadOnlyError:
        raise
    except working_copy.OutOfDateError as ex:
        raise OutOfDateError(str(ex)) from ex
    except Exception as ex:
        raise NotCommittedError(f"{type(ex).__name__}: {ex}") from ex


async def save(
    roster: Roster,
    changes: list[store.Change],
    provenance: store.Provenance,
    *,
    removed: Iterable[str] = (),
) -> None:
    """Save a change to the roster, and once it is of record, commit the files it renders first.

    The one way every writer changes the roster - the feed, the write API, an import - so
    none of them can save without the files following. Of record, the commit comes first and a
    commit that fails saves nothing: the files are where an edit made round the roster is read
    back from (`for_update`), so a record ahead of them would be taken back by the next write.
    Raises where the commit fails.

    The read-only switch is asked before the commit (`commit`), and not again once it has landed: the record is
    saved whatever the switch says by then, so that svn never says a change the record does not.
    """
    summary = "; ".join(change.summary for change in changes)
    committed = await sync(roster, f"Updating committee-info from the roster ({provenance.source}): {summary}")
    saved = store.save_committed if committed else store.save
    await saved(roster, changes, provenance, removed=removed)


@contextlib.asynccontextmanager
async def for_update() -> AsyncIterator[Roster]:
    """The roster as the files have it at head, for a change that will be committed. The caller holds
    `store.LOCK`.

    Of record, the roster writes the files and nobody else in BAT does - but Whimsy and a person with
    svn still may. The working copy is taken to head, and where the record no longer renders it, the
    files are read back in, keeping what only the record holds: an edit made round the roster is
    merged rather than overwritten. What of that edit the record cannot read is kept on the roster
    (`Roster.uncarried`), and refuses the commit rather than being taken out by it. That covers lines
    no reading holds, not an edit the record reads and overrides by design: a body ended and then
    listed again by hand stays ended (`store._carry_over`), and the commit takes the listing out.

    The revisions are pinned until the caller is done, so a commit landing in between is refused rather
    than reverted (`working_copy.Files.for_update`) - and the write made again reads it back
    (`OutOfDateError`).
    """
    async with working_copy.get().for_update() as (ci_text, ci_yaml):
        roster = await store.load()
        if config.get().roster.of_record and roster.seeded and await differences(roster):
            _LOGGER.info("roster: committee-info was changed round the roster, reading it back")
            roster = await store.seed(ci_text, ci_yaml, yaml_text(), kept=roster)
            txt, yaml = rendering.unread(ci_text, ci_yaml, _working_copy(File.CI_TXT), yaml_text())
            roster.uncarried = {
                file.value: lines for file, lines in ((File.CI_TXT, txt), (File.CI_YAML, yaml)) if lines
            }
            if roster.uncarried:
                _LOGGER.warning("roster: %s", UncarriedError(roster.uncarried))
        yield roster
