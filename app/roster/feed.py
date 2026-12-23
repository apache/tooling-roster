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

"""The roster service's first input: what the board decided, from the board records feed.

The board decides a body's existence and who chairs it; everything after that is the write API's
(`app.roster.api.record`). From the feed come the four verbs 1.0 has - establish, terminate,
rename, chair - the two 1.5 adds for an office being created and ended, the line 2.1 says an office
reports on, the office holders the appointments name, and the seats on the board they fill or a
director leaves.

Seeded from committee-info.txt and .yaml the first time it runs, and every publication that exists
at that moment is recorded as skipped: BAT's apply writes the files before it publishes, so the
files already carry every decision published before the seed. The changes are idempotent for the
same reason - a publication that arrives after the files were written finds the record already says
it - so a race between the two costs nothing.

The roster keeps its own place in the feed, in its own database (`FeedConsumption`), and reads the feed
through the client (`board_record_client`), as a consumer outside BAT would: `consume` below.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Final, Protocol

from asfauthz.service_identity import ROSTER, acting_as

from app import config, pubsub, read_only
from app.actions import board_record_client
from app.actions.board_record_client import (
    CHAIR,
    DIRECTOR_SEATS,
    ESTABLISH,
    ESTABLISH_OFFICE,
    RENAME,
    RESIGNED,
    SEATING,
    TERMINATE,
    TERMINATE_OFFICE,
)
from app.roster import change_feed, changes, files, former_ids, readback, reporting_lines, store, working_copy
from app.roster import service as roster_service
from app.roster.record import BOARD
from app.roster.store import Change
from app.roster.tables import ConsumptionState

if TYPE_CHECKING:
    from collections.abc import Sequence

    from app.config import PubSubConfig
    from app.roster.record import Body
    from app.roster.tables import FeedConsumption

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

CONSUMER: Final[str] = "roster"


async def seed_if_needed() -> store.Roster | None:
    """Seed the roster from the working copy's files if it never has been - the seeded roster, or None
    where it already was. One row read where it was, which is every time but the first.

    The log is read before the files, so that a log that cannot be read seeds nothing: seeded first, the
    roster would skip nothing, and its next catch-up would apply every publication there has been over files
    that carry each of them already - an old chair over a newer one. A publication made between the two
    reads is not skipped, and is applied over files that may already carry it, which its changes allow."""
    if await store.is_seeded():
        return None

    published = await board_record_client.publications()
    ci_text, ci_yaml = await working_copy.get().load_ci()
    roster = await store.seed(ci_text, ci_yaml, files.yaml_text())
    await roster_service.record_roster_reading("seed")

    for publication in published:
        await roster_service.record_feed_consumption(
            CONSUMER,
            publication.agenda_id,
            publication.sequence,
            ConsumptionState.SKIPPED,
            "the roster was seeded from files that already carry it",
        )
    _LOGGER.info("roster: seeded %s bodies from committee-info", len(roster.bodies))
    return roster


async def ensure_seeded() -> store.Roster:
    """The roster, seeded from the working copy's files first if it never has been."""
    return await seed_if_needed() or await store.load()


_Moved = tuple[list[Change], list[str]]
"""What one decision changed, and the ids it moved a body away from."""


def _establish(bodies: dict[str, Body], action: dict[str, Any], decision: dict[str, Any], on: str) -> _Moved:
    project = action["project"]
    establishment = changes.Establishment(
        project=project,
        name=action["name"],
        chair=action["chair"],
        members=action["members"],
        scope=decision.get("scope"),
    )
    if not changes.establish(bodies, establishment, on):
        return [], []
    return [Change(project, f"established by the board: {decision['title']}")], []


def _terminate(bodies: dict[str, Body], action: dict[str, Any], decision: dict[str, Any], on: str) -> _Moved:
    project, destination = action["project"], action.get("destination", {})
    merged_into = destination.get("project") if destination.get("kind") == "project" else None
    if not changes.terminate(
        bodies, project=project, on=on, merged_into=merged_into, joining=destination.get("members")
    ):
        return [], []
    touched = [Change(project, f"ended by the board: {decision['title']}")]
    if merged_into in bodies:
        touched.append(Change(merged_into, f"took on {project}'s works: {decision['title']}"))
    return touched, []


def _rename(bodies: dict[str, Body], action: dict[str, Any], decision: dict[str, Any], on: str) -> _Moved:
    project, previous = action["project"], action["previous"]
    if not changes.rename(bodies, previous=previous, project=project, name=action["name"], on=on):
        return [], []
    return [Change(project, f"renamed from {action['previous_name']}: {decision['title']}")], [previous]


def _chair(bodies: dict[str, Body], action: dict[str, Any], decision: dict[str, Any], _on: str) -> _Moved:
    project = action["project"]
    if not changes.change_chair(bodies, project=project, chair=action["chair"]):
        return [], []
    return [Change(project, f"chair changed to {action['chair']}: {decision['title']}")], []


def _establish_office(bodies: dict[str, Body], action: dict[str, Any], decision: dict[str, Any], on: str) -> _Moved:
    office = action["project"]
    taking_over = any(
        other["verb"] == TERMINATE and other.get("destination") == {"kind": "office", "project": office}
        for other in decision.get("actions", [])
    )
    create = changes.take_over if taking_over else changes.establish_office
    if not create(bodies, office=office, name=action["name"], holder=action["holder"], on=on):
        return [], []
    return [Change(office, f"office created by the board: {decision['title']}")], []


def _terminate_office(bodies: dict[str, Body], action: dict[str, Any], decision: dict[str, Any], on: str) -> _Moved:
    office = action["project"]
    if not changes.terminate_office(bodies, office=office, on=on):
        return [], []
    return [Change(office, f"office ended by the board: {decision['title']}")], []


_BY_VERB: Final[dict[str, Callable[[dict[str, Body], dict[str, Any], dict[str, Any], str], _Moved]]] = {
    ESTABLISH: _establish,
    TERMINATE: _terminate,
    RENAME: _rename,
    CHAIR: _chair,
    ESTABLISH_OFFICE: _establish_office,
    TERMINATE_OFFICE: _terminate_office,
}


def _decision(roster: store.Roster, decision: dict[str, Any], on: str) -> _Moved:
    """What one decision's actions change, and the ids they moved a body away from. Nothing for a verb
    the roster has no use for.

    Every action the decision carries or none of them, because one vote adopted them all: several are
    laid over a copy, and a refusal of any leaves the roster as it was. A PMC is not ended unless the
    office its resolution creates to take over its work is created too. One alone is laid over the
    roster itself, since each change refuses before it writes anything.
    """
    actions = [(apply, action) for action in decision.get("actions", []) if (apply := _BY_VERB.get(action["verb"]))]
    if not actions:
        return [], []
    bodies = copy.deepcopy(roster.bodies) if len(actions) > 1 else roster.bodies
    made: list[Change] = []
    vacated: list[str] = []
    for apply, action in actions:
        touched, moved = apply(bodies, action, decision, on)
        made += touched
        vacated += moved
    if bodies is not roster.bodies:
        roster.bodies.clear()
        roster.bodies.update(bodies)
    return made, vacated


def apply_document(
    roster: store.Roster, document: dict[str, Any], *, noted: list[str] | None = None
) -> tuple[list[Change], list[str], list[str]]:
    """Lay one meeting's record over the roster: the changes made, the ids vacated, what was refused -
    and, added to `noted` where it is given, each line the record does not keep.

    The lines come once every decision's actions are laid, in the order the decisions are, so that an
    assistant created a resolution before its principal still reports to it.

    A line not kept is not a refusal. The apply sets aside a resolution its trial of the record refuses
    any of (`trial`), and a missing line is never a reason the resolution was not carried out."""
    on, document = document["meeting"], former_ids.followed(document, roster.bodies)
    made: list[Change] = []
    vacated: list[str] = []
    refused: list[str] = []
    taken: list[dict[str, Any]] = []

    for decision in document.get("decisions", []):
        try:
            touched, moved = _decision(roster, decision, on)
        except changes.RefusedChangeError as ex:
            refused.append(str(ex))
            continue
        made += touched
        vacated += moved
        taken.append(decision)
    made += reporting_lines.laid_over(roster.bodies, taken, on, [] if noted is None else noted)

    for appointment in document.get("appointments", []):
        try:
            made += _appointed(roster, appointment, on)
        except changes.RefusedChangeError as ex:
            refused.append(str(ex))

    return made, vacated, refused


def _appointed(roster: store.Roster, appointment: dict[str, Any], on: str) -> list[Change]:
    """An office's new holder, or a seat on the board filled or left."""
    uid, verb, office = appointment.get("person"), appointment.get("verb"), appointment["office"]
    if uid is None:
        return []
    if office == DIRECTOR_SEATS:
        return _director(roster.bodies.get(BOARD), uid, verb, on)
    if verb in SEATING and changes.change_holder(roster.bodies, office=office, holder=uid):
        return [Change(office, f"{uid} appointed")]
    return []


def _director(board: Body | None, uid: str, verb: str | None, on: str) -> list[Change]:
    """A seat the board filled, or one a director left - where the record has the board, which it does
    once committee-info.txt carries its directors. Without one it is refused, which the run says."""
    if board is None and (verb in SEATING or verb == RESIGNED):
        raise changes.RefusedChangeError(f"the roster has no board to record {uid} as {verb} on")
    if board is None:
        return []
    if verb in SEATING and changes.add_pmc_member(board, uid, on):
        return [Change(BOARD, f"{uid} seated as a director on {on}")]
    if verb == RESIGNED and changes.remove_pmc_member(board, uid, on):
        return [Change(BOARD, f"{uid} left the board on {on}")]
    return []


async def _laid_over(
    publication: board_record_client.Publication, document: dict[str, Any]
) -> tuple[list[str], list[str]]:
    """One meeting's record laid over the roster at the files' head and saved: what it refused, and the
    lines it did not keep."""
    noted: list[str] = []
    async with files.for_update() as roster:
        made, vacated, refused = apply_document(roster, document, noted=noted)
        if made:
            provenance = store.Provenance("feed", publication=f"{publication.agenda_id}/{publication.sequence}")
            await files.save(roster, made, provenance, removed=vacated)
        if BOARD not in roster.bodies:
            await store.log_changes(change_feed.board_seats(document))
    return refused, noted


async def _apply(
    publication: board_record_client.Publication, document: dict[str, Any]
) -> tuple[ConsumptionState, str | None]:
    """One meeting's record laid over the roster. Whatever goes wrong is this publication's failure,
    recorded rather than raised, and the catch-up stops there until it applies.

    A change the record refuses is not a failure: it is refused however often it is tried, so
    holding the catch-up on it would keep every later meeting out of the roster for good. The rest of
    the meeting is saved, and the refusal is said on the run - as is a line the record did not keep.

    A commit svn refuses as out of date saved nothing, and the meeting is laid over the files once more,
    from their new head (`files.again_if_out_of_date`)."""
    try:
        refused, noted = await files.again_if_out_of_date(lambda: _laid_over(publication, document))
    except read_only.ReadOnlyError:
        raise  # not this publication's failure, and recorded nowhere: the catch-up stops (`read_only.held`)
    except Exception as ex:
        _LOGGER.exception("roster: %s/%s was not applied", publication.agenda_id, publication.sequence)
        return ConsumptionState.FAILED, f"{type(ex).__name__}: {ex}"
    if refused:
        _LOGGER.warning("roster: %s/%s refused %s", publication.agenda_id, publication.sequence, refused)
    if noted:
        _LOGGER.info("roster: %s/%s did not keep %s", publication.agenda_id, publication.sequence, noted)
    said = [f"{what}: " + "; ".join(each) for what, each in (("refused", refused), ("not kept", noted)) if each]
    return ConsumptionState.APPLIED, "; ".join(said) or None


@read_only.held
@acting_as(ROSTER)
async def catch_up() -> None:
    """Apply every publication the roster has not applied yet, seeding it first if it has to be - and,
    of record, commit whatever the record renders and the files do not yet say, once what was changed
    round the roster has been read back in. What that changes reaches the directory service as the
    roster's own changes (`change_feed`).

    The commit is made though the feed did not answer for a document, or refused, and the feed's error is
    raised after it: what the record holds is not left out of the files for want of one meeting. Where the
    commit fails too, it is logged, and the feed's error is the one raised, which the listener and the
    hourly task say at a level of their own."""
    async with store.LOCK:
        await seed_if_needed()
        try:
            await consume(CONSUMER, _apply)
        except board_record_client.UnavailableError, board_record_client.RefusedError:
            try:
                await _committed()
            except read_only.ReadOnlyError:
                raise  # the switch, not a failure: the catch-up stops quietly (`read_only.held`)
            except Exception:
                _LOGGER.exception("roster: committee-info was not committed after the feed failed")
            raise
        await _committed()
        # a decision recorded since an edit was read back is found now, not only when the edit is read
        await readback.check_again()


async def _committed() -> None:
    """Of record, whatever the record renders and the files do not yet say, committed."""
    if config.get().roster.of_record:
        async with files.for_update() as roster:
            await files.sync(roster, "Updating committee-info from the roster: catching up")


@acting_as(ROSTER)
async def reread() -> store.Roster:
    """The roster read again from the files, keeping what only it holds.

    Before the flip the files are where the roster changes - by hand, by Whimsy, by BAT's own apply -
    so they are read whole, and a roster read once and never again would drift further from them
    every day. Of record the roster writes them, and they are read back only where they say something
    the record does not render: an edit made round the roster, by Whimsy or by hand.

    A reading that succeeds is recorded (`RosterReading`): one that leaves lines of an edit unread
    (`Roster.uncarried`) has not logged all that changed, and is not.
    """
    async with store.LOCK:
        if config.get().roster.of_record:
            async with files.for_update() as roster:
                pass
        else:
            kept = await store.load()
            ci_text, ci_yaml = await working_copy.get().load_ci()
            roster = await store.seed(ci_text, ci_yaml, files.yaml_text(), kept=kept if kept.seeded else None)
        if not roster.uncarried:
            await roster_service.record_roster_reading("reread")
        return roster


async def rekey(old_agenda_id: str, new_agenda_id: str) -> None:
    """Move the roster's place in the feed with a rescheduled meeting (`board_record_feed.on_rekey`), under the
    lock its catch-ups hold: a catch-up under way would otherwise record what it made of the meeting's
    publication under the old id, after the rows had moved, and find it unapplied under the new one."""
    async with store.LOCK:
        await roster_service.rekey_feed_consumptions(old_agenda_id, new_agenda_id)


@read_only.held
@acting_as(ROSTER)
async def read_back() -> None:
    """Of record, an edit made round the roster - by Whimsy, by hand - read into it, for BAT to load its
    committees from. Nothing before the flip, when BAT loads them from the files themselves.

    Whatever stops it is logged rather than raised: BAT then loads the committees as the record stands,
    which is better than loading none, and the next write says why the files cannot be read.
    """
    if not config.get().roster.of_record:
        return
    try:
        await reread()
    except read_only.ReadOnlyError:
        raise  # the switch, not a failure: the reading stops quietly (`read_only.held`)
    except Exception:
        _LOGGER.exception("roster: committee-info could not be read back")


# --- the roster's place in the board records feed (docs/board-records-feed.md) ----------------------


class Published(Protocol):
    """A publication as `held_behind` reads it: its meeting and its sequence. BAT core's log and the client's
    `Publication` both answer it."""

    @property
    def agenda_id(self) -> str: ...

    @property
    def sequence(self) -> int: ...


Apply = Callable[[board_record_client.Publication, dict[str, Any]], Awaitable[tuple[ConsumptionState, str | None]]]
"""What a consumer does with one publication and its document, and what it made of it."""

DONE: Final[frozenset[ConsumptionState]] = frozenset(
    {ConsumptionState.APPLIED, ConsumptionState.SKIPPED, ConsumptionState.SUPERSEDED}
)


def held_behind(
    publications: Sequence[Published], consumptions: Sequence[FeedConsumption]
) -> dict[tuple[str, int], str]:
    """Every publication one consumer has not finished that waits on a failed one, by the failure it
    waits on - `meeting/sequence`. `publications` in cursor order, as `consume` applies them, and
    `consumptions` that consumer's alone.

    Only the newest sequence of a meeting holds anything up: an older one that failed is superseded
    when `consume` next reaches it, as `_consumed` does, rather than tried again."""
    states = {(c.agenda_id, c.sequence): c.state for c in consumptions}
    newest = {publication.agenda_id: publication.sequence for publication in publications}
    held: dict[tuple[str, int], str] = {}
    failure: str | None = None
    for publication in publications:
        key = (publication.agenda_id, publication.sequence)
        state = states.get(key)
        if failure is not None and state not in DONE:
            held[key] = failure
        elif failure is None and state == ConsumptionState.FAILED and publication.sequence == newest[key[0]]:
            failure = f"{publication.agenda_id}/{publication.sequence}"
    return held


async def consume(consumer: str, apply: Apply) -> None:
    """Apply every publication this consumer has not applied yet, in the feed's cursor order. The log
    and each document are read as BAT core's API answers them (`board_record_client`), the whole log each
    time: a correction to an earlier meeting sorts before any cursor, and only what this consumer
    recorded says it was applied.

    Only the newest sequence of a meeting is applied: a publication is the meeting's whole record,
    and the store keeps only the newest reading, so an older one is superseded rather than applied.
    The caller holds whatever lock keeps two of its own catch-ups apart.

    A failure is recorded with its reason and stops the catch-up there: everything after it waits
    until it applies, at a later catch-up. Decisions take effect in the order the board took them,
    and applying a later meeting past one that failed would let the earlier one, once it went
    through, put its answers back over the later one's. A meeting published again while this ran
    stops it too, since the newer sequence is not in what it read. Where the feed does not answer for a
    document, or refuses, the failure is recorded and the feed's error raised, so that the listener and
    the hourly task say the catch-up failed; so is one where the log cannot be read, before anything is
    recorded.

    What this cannot keep in order is a meeting published again after a later one was applied - a
    resolution carried out late republishes the meeting's whole record, and nothing here can tell
    its new decision from the ones already applied. It is applied, and the run names the later
    meeting it went over.
    """
    publications = await board_record_client.publications()
    consumptions = await roster_service.get_feed_consumptions(consumer)
    done = {(c.agenda_id, c.sequence) for c in consumptions if c.state in DONE}
    held = {c.agenda_id for c in consumptions if c.state == ConsumptionState.APPLIED}
    newest = {publication.agenda_id: publication.sequence for publication in publications}

    for publication in publications:
        if (publication.agenda_id, publication.sequence) in done:
            continue
        state, detail = await _read_or_recorded(consumer, publication, newest[publication.agenda_id], apply)
        if state == ConsumptionState.APPLIED:
            detail = _over_a_later_meeting(consumer, publication.agenda_id, held, detail)
            held.add(publication.agenda_id)
        await roster_service.record_feed_consumption(
            consumer, publication.agenda_id, publication.sequence, state, detail
        )
        # superseded as the newest this run read: published again while it ran
        stopped = state == ConsumptionState.FAILED or (
            state == ConsumptionState.SUPERSEDED and publication.sequence == newest[publication.agenda_id]
        )
        if stopped:
            _LOGGER.warning("%s: stopped at %s/%s: %s", consumer, publication.agenda_id, publication.sequence, detail)
            return


def _over_a_later_meeting(consumer: str, agenda_id: str, held: set[str], detail: str | None) -> str | None:
    """The run's detail, naming the latest meeting already applied that this one was applied after."""
    later = max((meeting for meeting in held if meeting > agenda_id), default=None)
    if later is None:
        return detail
    _LOGGER.warning("%s: %s applied after %s, which it may have overridden", consumer, agenda_id, later)
    return "; ".join(filter(None, [detail, f"applied after {later}, which it may have overridden"]))


async def _read_or_recorded(
    consumer: str, publication: board_record_client.Publication, newest: int, apply: Apply
) -> tuple[ConsumptionState, str | None]:
    """`_consumed`, or - where the feed did not answer for the document, or refused - that failure recorded
    for `consumer` and the feed's error raised."""
    try:
        return await _consumed(publication, newest, apply)
    except _UnreadError as unread:
        await roster_service.record_feed_consumption(
            consumer, publication.agenda_id, publication.sequence, ConsumptionState.FAILED, unread.detail
        )
        raise unread.error from None


async def _consumed(
    publication: board_record_client.Publication, newest: int, apply: Apply
) -> tuple[ConsumptionState, str | None]:
    """What became of one publication: superseded by a newer sequence of its meeting, failed where its
    document cannot be read, or applied. `_UnreadError` where the feed does not answer for the document, or
    refuses: `consume` records the failure and raises the feed's error, for whoever woke it to record."""
    if publication.sequence != newest:
        return ConsumptionState.SUPERSEDED, None
    cursor = f"{publication.agenda_id}/{publication.sequence}"
    try:
        document = await board_record_client.document(publication.agenda_id)
    except (board_record_client.UnavailableError, board_record_client.RefusedError) as ex:
        raise _UnreadError(ex) from ex
    except Exception as ex:
        # recorded, as a consumer's own failure is: raised, it would stop the catch-up with nothing to
        # say why, and every later publication would read as not applied yet
        _LOGGER.exception("board records: could not read %s", cursor)
        return ConsumptionState.FAILED, f"{type(ex).__name__}: {ex}"
    if document is None or document["sequence"] < publication.sequence:
        # not superseded, which is done with: the log lists it, and a later catch-up may read it
        return ConsumptionState.FAILED, f"the feed has no document for {cursor}, which its log lists"
    if document["sequence"] > publication.sequence:
        # published again while this ran: the newer sequence is the one to apply
        return ConsumptionState.SUPERSEDED, None
    return await apply(publication, document)


class _UnreadError(Exception):
    """A document the feed did not answer for, or refused: `error`, and the failure it is recorded as."""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.error = error
        self.detail = f"{type(error).__name__}: {error}"


def listener(consumer: str, catch_up: pubsub.CatchUp, server: PubSubConfig) -> pubsub.PubSubListener:
    """A consumer's own subscription to the topic. An announcement carries nothing the consumer reads,
    since it reads the log, so each one is a catch-up, as is a gap in the stream."""
    return pubsub.PubSubListener(consumer, server, board_record_client.TOPIC, None, catch_up)
