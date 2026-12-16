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

"""Catching up on the board records feed: which publications a consumer applies, and in what order.

`app.roster.feed.consume` is tested with a consumer of the test's own standing in for the roster
service, because what it answers for is which publications are applied and when - not what the
consumer does with them. The feed is its fake on loopback (`board_records_fake`), asked over HTTP as the roster asks
it. And the roster's status (`GET /api/roster/status`), from which BAT's server status page says what the roster made
of each.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any

import pytest

from app import config
from app.actions import board_record_client
from app.roster import feed as roster_feed
from app.roster import service as roster_service
from app.roster import wire
from app.roster.tables import ConsumptionState, FeedConsumption

if TYPE_CHECKING:
    from tests.fakes.board_records import BoardRecordsFake

MEETING = "2025-06-18"
CONSUMER = "roster"
"""The name the stand-in consumes under: the roster's, so the server status page reports on it."""


class StandIn:
    """A consumer that applies a publication by recording its document, or refuses one it is told to."""

    def __init__(self) -> None:
        self.applied: list[dict[str, Any]] = []
        self.refusing: str | None = None

    async def apply(
        self, _publication: board_record_client.Publication, document: dict[str, Any]
    ) -> tuple[ConsumptionState, str | None]:
        if self.refusing is not None and self.refusing in _projects(document):
            raise ConnectionError("the consumer hung up")
        self.applied.append(document)
        return ConsumptionState.APPLIED, None

    async def catch_up(self) -> None:
        await roster_feed.consume(CONSUMER, self._recorded)

    async def _recorded(
        self, publication: board_record_client.Publication, document: dict[str, Any]
    ) -> tuple[ConsumptionState, str | None]:
        # as the roster's `_apply` does: whatever goes wrong is the publication's failure, recorded
        try:
            return await self.apply(publication, document)
        except Exception as ex:
            return ConsumptionState.FAILED, f"{type(ex).__name__}: {ex}"

    def projects(self) -> list[list[str]]:
        return [_projects(document) for document in self.applied]


def _projects(document: dict[str, Any]) -> list[str]:
    return [action["project"] for decision in document["decisions"] for action in decision["actions"]]


@pytest.fixture
def feed(app, board_records_fake: BoardRecordsFake, monkeypatch) -> BoardRecordsFake:
    """The board records feed on loopback, where the roster asks it, with nothing published until a test publishes."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    return board_records_fake


@pytest.fixture
async def consumer(running_app, feed: BoardRecordsFake):
    async with running_app.app_context():
        yield StandIn()


@pytest.fixture
def publish(feed: BoardRecordsFake):
    """A meeting's record published to the feed with these decisions, as its next sequence."""

    async def published(agenda_id: str, *decisions: dict[str, Any]) -> dict[str, Any]:
        return feed.publish(
            {
                "schema": {"major": 2, "minor": 1},
                "meeting": agenda_id,
                "origin": "authored",
                "published": f"{agenda_id}T21:30:00Z",
                "sequence": 1,
                "decisions": list(decisions),
                "appointments": [],
            }
        )

    return published


def a_decision(agenda_id: str, project: str) -> dict[str, Any]:
    """A decision establishing `project`, as the feed's document writes it."""
    return {
        "title": f"Establish the Apache {project.title()} Project",
        "anchor": f"section-{agenda_id}-{project}",
        "outcome": "approved",
        "actions": [
            {
                "verb": "establish",
                "project": project,
                "name": project.title(),
                "chair": "bt",
                "members": ["bt"],
                "source": {"kind": "direct"},
            }
        ],
    }


async def runs() -> dict[tuple[str, int], ConsumptionState]:
    return {(run.agenda_id, run.sequence): run.state for run in await roster_service.get_feed_consumptions(CONSUMER)}


async def test_a_publication_is_applied_once(consumer: StandIn, publish) -> None:
    await publish(MEETING, a_decision(MEETING, "kununu"))

    await consumer.catch_up()
    await consumer.catch_up()

    assert consumer.projects() == [["kununu"]], "a publication already applied was applied again"
    assert await runs() == {(MEETING, 1): ConsumptionState.APPLIED}


async def test_only_the_newest_publication_of_a_meeting_is_applied(consumer: StandIn, publish) -> None:
    """A publication is the meeting's whole record, and the store keeps only the newest reading -
    so an older sequence could not be read back if it were wanted, and is not wanted."""
    await publish(MEETING, a_decision(MEETING, "kununu"))
    await publish(MEETING, a_decision(MEETING, "kununu"), a_decision(MEETING, "carbuncle"))

    await consumer.catch_up()

    assert await runs() == {(MEETING, 1): ConsumptionState.SUPERSEDED, (MEETING, 2): ConsumptionState.APPLIED}
    assert [sorted(projects) for projects in consumer.projects()] == [["carbuncle", "kununu"]]


async def test_meetings_are_applied_in_the_feeds_order(consumer: StandIn, publish) -> None:
    await publish("2025-07-16", a_decision("2025-07-16", "later"))
    await publish(MEETING, a_decision(MEETING, "earlier"))

    await consumer.catch_up()

    assert consumer.projects() == [["earlier"], ["later"]]


async def test_a_failed_publication_holds_back_every_later_one_until_it_applies(consumer: StandIn, publish) -> None:
    """A decision takes effect in the order the board took it. Applying July past a June that failed
    would let June, once it went through, put its answers back over July's - so July waits."""
    await publish(MEETING, a_decision(MEETING, "kununu"))
    await publish("2025-07-16", a_decision("2025-07-16", "carbuncle"))
    consumer.refusing = "kununu"

    await consumer.catch_up()

    assert await runs() == {(MEETING, 1): ConsumptionState.FAILED}, "July was applied past June"
    failed = next(run for run in await roster_service.get_feed_consumptions(CONSUMER))
    assert failed.detail == "ConnectionError: the consumer hung up", "the reason is what /admin shows"

    await consumer.catch_up()

    assert await runs() == {(MEETING, 1): ConsumptionState.FAILED}, "and while it goes on failing, July still waits"

    consumer.refusing = None
    await consumer.catch_up()

    assert await runs() == {(MEETING, 1): ConsumptionState.APPLIED, ("2025-07-16", 1): ConsumptionState.APPLIED}
    assert consumer.projects() == [["kununu"], ["carbuncle"]], "in order"


async def test_a_meeting_published_again_mid_catch_up_holds_back_the_ones_after_it(
    consumer: StandIn, publish, feed: BoardRecordsFake, monkeypatch
) -> None:
    """June published again while a catch-up runs: the sequence this run read is superseded, and the
    newer one is not in what it read. Going on to July would apply July before June."""
    await publish(MEETING, a_decision(MEETING, "kununu"))
    await publish("2025-07-16", a_decision("2025-07-16", "carbuncle"))
    read_back = board_record_client.document

    async def published_again_on_first_read(agenda_id: str):
        if agenda_id == MEETING and await runs() == {}:
            await publish(MEETING, a_decision(MEETING, "kununu"))
        return await read_back(agenda_id)

    monkeypatch.setattr(board_record_client, "document", published_again_on_first_read)
    await consumer.catch_up()

    assert await runs() == {(MEETING, 1): ConsumptionState.SUPERSEDED}, "July was applied ahead of June"

    await consumer.catch_up()

    assert consumer.projects() == [["kununu"], ["carbuncle"]], "in order"


async def test_a_meeting_published_again_after_a_later_one_says_so(consumer: StandIn, publish) -> None:
    """A resolution of June's carried out after July was applied publishes June's whole record again,
    which lays June's chairs over July's. Nothing here can tell June's new decision from its old ones,
    so it is applied - and the run says which later meeting it went over, for somebody to look."""
    await publish(MEETING, a_decision(MEETING, "kununu"))
    await publish("2025-07-16", a_decision("2025-07-16", "carbuncle"))
    await consumer.catch_up()
    await publish(MEETING, a_decision(MEETING, "kununu"), a_decision(MEETING, "flume"))
    await consumer.catch_up()

    again = next(run for run in await roster_service.get_feed_consumptions(CONSUMER) if run.sequence == 2)
    assert again.state == ConsumptionState.APPLIED
    assert again.detail == "applied after 2025-07-16, which it may have overridden"


async def test_a_catch_up_that_cannot_read_a_publication_records_why(consumer: StandIn, publish, monkeypatch) -> None:
    """Raised, it would stop the catch-up with nothing recorded, and the page would say every
    publication from there on had not been applied - true, and silent about the reason."""

    async def unreadable(_agenda_id: str) -> None:
        raise LookupError("no such record")

    monkeypatch.setattr(board_record_client, "document", unreadable)
    await publish(MEETING, a_decision(MEETING, "kununu"))
    await publish("2025-07-16", a_decision("2025-07-16", "carbuncle"))

    await consumer.catch_up()

    assert await runs() == {(MEETING, 1): ConsumptionState.FAILED}, "and stopped there"


def _publication(agenda_id: str, sequence: int) -> board_record_client.Publication:
    published = datetime.datetime.fromisoformat(f"{agenda_id}T21:30:00Z")
    return board_record_client.Publication(agenda_id=agenda_id, sequence=sequence, published_at=published)


def _ran(agenda_id: str, sequence: int, state: ConsumptionState) -> FeedConsumption:
    return FeedConsumption(consumer=CONSUMER, agenda_id=agenda_id, sequence=sequence, state=state)


def test_a_publication_waits_on_the_first_failure_ahead_of_it() -> None:
    """`consume` stops at the first failure it reaches, so that is the one everything after it waits
    on - a later failure from an earlier run included."""
    publications = [_publication("2025-06-18", 1), _publication("2025-07-16", 1), _publication("2025-08-20", 1)]
    consumptions = [
        _ran("2025-06-18", 1, ConsumptionState.FAILED),
        _ran("2025-07-16", 1, ConsumptionState.FAILED),
    ]

    assert roster_feed.held_behind(publications, consumptions) == {
        ("2025-07-16", 1): "2025-06-18/1",
        ("2025-08-20", 1): "2025-06-18/1",
    }


def test_an_older_sequence_that_failed_holds_nothing_up() -> None:
    """The meeting was published again, and `consume` supersedes the old sequence rather than trying
    it, so nothing waits on its failure."""
    publications = [_publication("2025-06-18", 1), _publication("2025-06-18", 2), _publication("2025-07-16", 1)]
    consumptions = [_ran("2025-06-18", 1, ConsumptionState.FAILED)]

    assert roster_feed.held_behind(publications, consumptions) == {}


# --- what the roster's status says about it, for BAT's server status page ---------------------------


def _meetings(count: int) -> list[str]:
    return [f"2024-{month:02d}-{day:02d}" for month in range(1, 13) for day in (10, 20, 28)][:count]


async def _status(authenticated_client) -> list[wire.Consumed]:
    """What the roster made of each publication, as its status answers BAT's server status page, in the feed's
    cursor order."""
    admin = await authenticated_client("halldor", roles="admin")
    answer = await admin.get("/api/roster/status")
    assert answer.status_code == 200, await answer.get_data(as_text=True)
    return wire.Status.model_validate(await answer.get_json()).publications


async def test_the_status_says_what_the_roster_did(consumer: StandIn, publish, authenticated_client) -> None:
    """The secretary's checklist says only that the record was published; the server status page is
    where what became of it is said, and a failure has to be readable there with its reason - and
    every publication after it says it is waiting on that failure, rather than looking untried."""
    await publish(MEETING, a_decision(MEETING, "kununu"))
    await publish("2025-07-16", a_decision("2025-07-16", "carbuncle"))
    await roster_service.record_feed_consumption(CONSUMER, MEETING, 1, ConsumptionState.FAILED, "LookupError: no body")

    publications = await _status(authenticated_client)

    assert [(p.meeting, p.state, p.detail, p.finished) for p in publications] == [
        (MEETING, "failed", "LookupError: no body", False),
        ("2025-07-16", f"waiting on {MEETING}/1", None, False),
    ], "a failure with its reason, and the one after it waiting on it"


async def test_every_publication_after_an_old_failure_waits_on_it(
    consumer: StandIn, publish, authenticated_client
) -> None:
    """Everything after a failure waits on it, however many there are: the page keeps every one the roster has
    still to finish, and the failure they wait on with them."""
    meetings = _meetings(30)
    for meeting in meetings:
        await publish(meeting, a_decision(meeting, "kununu"))
    await roster_service.record_feed_consumption(CONSUMER, meetings[0], 1, ConsumptionState.FAILED, "boom")

    publications = await _status(authenticated_client)

    assert len(publications) == 30
    assert (publications[0].meeting, publications[0].state) == (meetings[0], "failed")
    assert {p.state for p in publications[1:]} == {f"waiting on {meetings[0]}/1"}
    assert not any(p.finished for p in publications)


async def test_applied_skipped_and_superseded_publications_are_finished(
    consumer: StandIn, publish, authenticated_client
) -> None:
    """Finished is applied, skipped or superseded: each is done with, and BAT's page lists none of them past the
    newest."""
    meetings = _meetings(30)
    finished = {meetings[0]: ConsumptionState.SKIPPED, meetings[1]: ConsumptionState.SUPERSEDED}
    for meeting in meetings:
        await publish(meeting, a_decision(meeting, "kununu"))
        state = finished.get(meeting, ConsumptionState.APPLIED)
        await roster_service.record_feed_consumption(CONSUMER, meeting, 1, state, None)

    publications = await _status(authenticated_client)

    assert [p.meeting for p in publications] == meetings
    assert all(p.finished for p in publications)
    assert [p.state for p in publications[:3]] == ["skipped", "superseded", "applied"]


async def test_another_consumer_s_place_in_the_feed_is_not_the_roster_s(
    consumer: StandIn, publish, authenticated_client
) -> None:
    """The roster's status says what the roster made of each publication, whatever another consumer of the
    feed recorded for the same one - its failure neither shows there nor holds the roster's later ones."""
    for meeting in (MEETING, "2025-07-16", "2025-08-20"):
        await publish(meeting, a_decision(meeting, "kununu"))
    for meeting in (MEETING, "2025-07-16"):
        await roster_service.record_feed_consumption(CONSUMER, meeting, 1, ConsumptionState.APPLIED, None)
    # one the roster has applied too, and one it has not reached
    for meeting in (MEETING, "2025-08-20"):
        await roster_service.record_feed_consumption("another", meeting, 1, ConsumptionState.FAILED, "not the roster's")

    publications = await _status(authenticated_client)

    assert [(p.meeting, p.state, p.detail) for p in publications] == [
        (MEETING, "applied", None),
        ("2025-07-16", "applied", None),
        ("2025-08-20", "not applied yet", None),
    ]
