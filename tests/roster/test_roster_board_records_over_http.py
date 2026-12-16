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

"""The roster with the board records feed asked over HTTP, the only way it asks it: each place it reads the feed,
answered by the feed's fake on loopback (`tests.fakes.board_records`), and what each does where the feed does not
answer or refuses the request - nothing at the url, or the fake made to answer so."""

from __future__ import annotations

import copy
import datetime
from typing import TYPE_CHECKING, Any

import pytest
from asfauthz.quart import service_http

from app import config
from app.actions import board_record_client
from app.roster import feed, files, line_import, readback, status, store, wire
from app.roster import service as roster_service
from app.roster.tables import ConsumptionState
from tests.fakes.serving import nowhere

if TYPE_CHECKING:
    from tests.fakes.board_records import BoardRecordsFake

CONSUMER = "a-consumer"
JUNE = datetime.date(2025, 6, 18)


def board_records_at(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    """The board records feed asked at `url`."""
    monkeypatch.setattr(config.get().board_records, "url", url)


async def _seeded_with_nothing_published() -> store.Roster:
    """The roster seeded from the fixture's files, the feed's log answering that nothing was published - whatever
    the feed at the url would answer, which a test asks after."""

    async def nothing(after: Any = None) -> list[Any]:
        return []

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(board_record_client, "publications", nothing)
        async with store.LOCK:
            return await feed.ensure_seeded()


@pytest.fixture(params=["unavailable", "refused"])
def feed_that_cannot(request, board_records_fake) -> tuple[str, type[Exception]]:
    """A feed url nothing can be read at, and what the client raises there: nothing answers, or the feed
    refuses every request, as its routes refuse one with neither a session nor a JWT they can check."""
    if request.param == "unavailable":
        return nowhere(), service_http.UnavailableError
    board_records_fake.refuse()
    return board_records_fake.url, service_http.RefusedError


@pytest.fixture
def applied() -> list[tuple[str, int, str]]:
    return []


@pytest.fixture
def apply(applied):
    """A consumer's apply that keeps what it was given: each publication, and the meeting its document is of."""

    async def applying(publication: Any, document: dict[str, Any]) -> tuple[ConsumptionState, str | None]:
        applied.append((publication.agenda_id, publication.sequence, document["meeting"]))
        return ConsumptionState.APPLIED, None

    return applying


# --- the catch-up: `publications`, then `document` -------------------------------------------------


async def test_a_consumer_catches_up_on_the_feed_over_http(
    running_app, board_records_fake, apply, applied, monkeypatch
) -> None:
    _published(board_records_fake, "2025-07-16", "2025-06-18", "2025-07-16")
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        await feed.consume(CONSUMER, apply)
        consumed = await roster_service.get_feed_consumptions(CONSUMER)

    assert applied == [("2025-06-18", 1, "2025-06-18"), ("2025-07-16", 2, "2025-07-16")]
    assert board_records_fake.asked == [
        "GET /api/board-records/publications",
        "GET /api/board-records/2025-06-18",
        "GET /api/board-records/2025-07-16",
    ]
    assert {(c.agenda_id, c.sequence, c.state) for c in consumed} == {
        ("2025-06-18", 1, ConsumptionState.APPLIED),
        ("2025-07-16", 1, ConsumptionState.SUPERSEDED),
        ("2025-07-16", 2, ConsumptionState.APPLIED),
    }


async def test_a_log_the_feed_cannot_answer_is_raised_and_records_nothing(
    running_app, board_records_fake, feed_that_cannot, apply, applied, monkeypatch
) -> None:
    """Raised, for whoever woke the catch-up to record, before anything is recorded: the next catch-up reads
    the whole log again."""
    url, raised = feed_that_cannot
    _published(board_records_fake, "2025-06-18")
    board_records_at(monkeypatch, url)

    async with running_app.app_context():
        with pytest.raises(raised):
            await feed.consume(CONSUMER, apply)
        consumed = await roster_service.get_feed_consumptions(CONSUMER)

    assert (applied, consumed) == ([], [])


async def test_the_listener_records_a_catch_up_whose_log_the_feed_cannot_answer(
    running_app, feed_that_cannot, apply, monkeypatch
) -> None:
    """The server status page says it, and the listener catches up again with a later payload."""
    url, raised = feed_that_cannot
    board_records_at(monkeypatch, url)
    server = config.PubSubConfig.model_validate({"url": "http://pubsub.example", "user": "user", "passwd": "password"})

    async def catch_up() -> None:
        await feed.consume(CONSUMER, apply)

    listener = feed.listener(CONSUMER, catch_up, server)

    async with running_app.app_context():
        await listener._run_catch_up()

    assert listener._missed_events is True, "caught up again later"
    error = listener.health.last_catch_up_error
    assert error is not None and error.startswith(f"{raised.__name__}: "), error
    assert listener.health.catch_ups_last_24h == 0


def _published(fake: BoardRecordsFake, *meetings: str) -> None:
    """A publication of each meeting, with no decision or appointment, in the feed's fake: `derived`, as the
    route writes a meeting with no authored decision."""
    for meeting in meetings:
        fake.publish(
            {
                "schema": {"major": 2, "minor": 1},
                "meeting": meeting,
                "origin": "derived",
                "published": f"{meeting}T21:30:00Z",
                "sequence": 1,
                "decisions": [],
                "appointments": [],
            }
        )


def _documents_cannot(fake: BoardRecordsFake, how: str) -> None:
    """June and July published, and every document answered 503 or refused, as `how` says."""
    _published(fake, "2025-06-18", "2025-07-16")
    if how == "unavailable":
        fake.unavailable("document")
    else:
        fake.refuse(route="document")


@pytest.mark.parametrize(
    ("how", "raised"),
    [("unavailable", service_http.UnavailableError), ("refused", service_http.RefusedError)],
    ids=["unavailable", "refused"],
)
async def test_a_document_the_feed_cannot_answer_fails_its_publication_and_is_raised(
    running_app, board_records_fake, apply, applied, monkeypatch, how, raised
) -> None:
    """Recorded as failed, with why, so that the server status page says it on the publication's row; and
    raised, for the listener to record as a catch-up that failed. Nothing later is applied past it, and the
    next catch-up tries it again."""
    _documents_cannot(board_records_fake, how)
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        with pytest.raises(raised):
            await feed.consume(CONSUMER, apply)
        consumed = await roster_service.get_feed_consumptions(CONSUMER)

    assert applied == []
    [failed] = consumed
    assert (failed.agenda_id, failed.state) == ("2025-06-18", ConsumptionState.FAILED)
    assert (failed.detail or "").startswith(f"{raised.__name__}: "), failed.detail
    assert ConsumptionState.FAILED not in feed.DONE, "tried again at the next catch-up"


async def test_the_listener_records_a_catch_up_whose_document_the_feed_cannot_answer(
    running_app, board_records_fake, apply, monkeypatch
) -> None:
    server = config.PubSubConfig.model_validate({"url": "http://pubsub.example", "user": "user", "passwd": "password"})

    async def catch_up() -> None:
        await feed.consume(CONSUMER, apply)

    listener = feed.listener(CONSUMER, catch_up, server)
    _documents_cannot(board_records_fake, "unavailable")
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        await listener._run_catch_up()

    error = listener.health.last_catch_up_error
    assert error is not None and error.startswith("UnavailableError: "), error
    assert listener.health.catch_ups_last_24h == 0


async def test_a_document_the_log_lists_and_the_feed_has_not_fails_and_nothing_is_done(
    running_app, board_records_fake, apply, applied, monkeypatch
) -> None:
    """A 404 for a publication the log lists: a feed that serves the log and not the documents. Superseded
    would be done with, and never applied; failed is tried again at every catch-up."""
    _published(board_records_fake, "2025-06-18", "2025-07-16")
    board_records_fake.answer("document", 404, {"error": "no such meeting"})
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        await feed.consume(CONSUMER, apply)
        await feed.consume(CONSUMER, apply)
        consumed = await roster_service.get_feed_consumptions(CONSUMER)

    assert applied == []
    assert [(c.agenda_id, c.state) for c in consumed] == [("2025-06-18", ConsumptionState.FAILED)]
    assert not any(c.state in feed.DONE for c in consumed)
    assert "2025-06-18/1" in (consumed[0].detail or "")


async def test_a_document_older_than_the_publication_the_log_lists_fails_and_is_not_superseded(
    running_app, board_records_fake, apply, applied, monkeypatch
) -> None:
    """A feed that answers June's first publication where its log lists the second: nothing newer replaces
    the second, so it is not done with."""
    published = "2025-06-18T21:30:00Z"
    board_records_fake.answer("publications", 200, [{"meeting": "2025-06-18", "sequence": 2, "published": published}])
    board_records_fake.answer("document", 200, {"meeting": "2025-06-18", "sequence": 1})
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        await feed.consume(CONSUMER, apply)
        consumed = await roster_service.get_feed_consumptions(CONSUMER)

    assert applied == []
    assert [(c.agenda_id, c.sequence, c.state) for c in consumed] == [("2025-06-18", 2, ConsumptionState.FAILED)]


async def test_anything_else_a_document_read_raises_fails_its_publication_and_the_catch_up_returns(
    running_app, board_records_fake, apply, applied, monkeypatch
) -> None:
    """As on main: only the feed not answering or refusing is raised. Anything else the read raises is the
    publication's own failure, recorded with why, and the catch-up returns."""

    async def broken(_meeting: str) -> dict[str, Any] | None:
        raise RuntimeError("not the feed")

    _published(board_records_fake, "2025-06-18")
    board_records_at(monkeypatch, board_records_fake.url)
    monkeypatch.setattr(board_record_client, "document", broken)

    async with running_app.app_context():
        await feed.consume(CONSUMER, apply)
        [failed] = await roster_service.get_feed_consumptions(CONSUMER)

    assert applied == []
    assert (failed.agenda_id, failed.state, failed.detail) == (
        "2025-06-18",
        ConsumptionState.FAILED,
        "RuntimeError: not the feed",
    )


@pytest.fixture
def synced(monkeypatch) -> list[str]:
    """The roster of record, and each commit its catch-up makes of the files, by message, rather than made."""
    import contextlib

    made: list[str] = []

    @contextlib.asynccontextmanager
    async def for_update() -> Any:
        yield object()

    async def sync(_roster: Any, message: str) -> None:
        made.append(message)

    monkeypatch.setattr(config.get().roster, "of_record", True)
    monkeypatch.setattr(files, "for_update", for_update)
    monkeypatch.setattr(files, "sync", sync)
    return made


async def test_of_record_the_catch_up_commits_the_files_though_a_document_cannot_be_read(
    running_app, seeded, synced, board_records_fake, monkeypatch
) -> None:
    """As on main, where the failure was recorded and the catch-up went on to commit what the record renders:
    a feed that does not answer for one meeting is no reason to leave the files behind the record. The feed's
    error is still raised, for the listener to record."""
    _documents_cannot(board_records_fake, "unavailable")
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        with pytest.raises(service_http.UnavailableError):
            await feed.catch_up()

    assert synced == ["Updating committee-info from the roster: catching up"]


async def test_where_the_commit_fails_too_the_feed_s_error_is_raised_and_the_commit_s_logged(
    running_app, seeded, synced, board_records_fake, monkeypatch, caplog
) -> None:
    """The feed's error is the one the listener and the hourly task say at a level of their own; the commit's
    is logged with its cause, and tried again at the next catch-up."""

    async def failing(_roster: Any, _message: str) -> None:
        raise files.NotCommittedError("svn went away")

    monkeypatch.setattr(files, "sync", failing)
    _documents_cannot(board_records_fake, "unavailable")
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        with pytest.raises(service_http.UnavailableError):
            await feed.catch_up()

    [logged] = [r for r in caplog.records if "committee-info was not committed" in r.getMessage()]
    assert logged.exc_info is not None and isinstance(logged.exc_info[1], files.NotCommittedError)


# --- the hourly task ------------------------------------------------------------------------------------


@pytest.fixture
def hourly(monkeypatch) -> list[str]:
    """The hourly task's other steps, recorded rather than run: the notices, and the roles read again. The directory
    runs apart, and catches up on the roster's own topic."""
    from app.roster import notices, roles

    ran: list[str] = []

    async def notices_caught_up() -> None:
        ran.append("notices")

    async def roles_read() -> None:
        pass

    monkeypatch.setattr(notices, "catch_up", notices_caught_up)
    monkeypatch.setattr(roles, "refresh", roles_read)
    return ran


async def test_the_hourly_task_goes_on_where_the_feed_cannot_answer_the_roster(
    running_app, feed_that_cannot, hourly, monkeypatch, caplog
) -> None:
    """Logged and passed over, so that the notices still catch up: a refusal as an error, since nothing presents
    what the feed takes, and a feed that does not answer as a warning."""
    from app import tasks

    url, raised = feed_that_cannot
    board_records_at(monkeypatch, url)

    async with running_app.app_context():
        await tasks.catch_up_and_read_the_roles_again()

    assert hourly == ["notices"]
    [logged] = [
        r for r in caplog.records if "the roster could not catch up on the board records feed" in r.getMessage()
    ]
    assert logged.levelname == ("ERROR" if raised is service_http.RefusedError else "WARNING")
    assert raised.__name__ in logged.getMessage()


async def test_the_hourly_task_logs_anything_else_the_roster_raises_and_returns(
    running_app, hourly, monkeypatch, caplog
) -> None:
    """As on main: committee-info the roster cannot read is logged, and the task returns, with the notices caught
    up. Only the feed's own errors are said at a level of their own."""
    from app import tasks

    async def uncarried(after: Any = None) -> list[Any]:
        raise files.UncarriedError({"committee-info.txt": ["a line at the end, from elsewhere"]})

    monkeypatch.setattr(board_record_client, "publications", uncarried)

    async with running_app.app_context():
        await tasks.catch_up_and_read_the_roles_again()

    assert hourly == ["notices"]
    [logged] = [
        r for r in caplog.records if "the roster could not catch up on the board records feed" in r.getMessage()
    ]
    assert logged.exc_info is not None and isinstance(logged.exc_info[1], files.UncarriedError)


# --- the seed: `publications` ------------------------------------------------------------------------


async def test_the_roster_seeds_over_http_and_skips_what_the_feed_had_published(
    running_app, board_records_fake, monkeypatch
) -> None:
    _published(board_records_fake, "2025-06-18")
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        async with store.LOCK:
            seeded = await feed.seed_if_needed()
        consumed = await roster_service.get_feed_consumptions(feed.CONSUMER)

    assert seeded is not None
    assert [(c.agenda_id, c.sequence, c.state) for c in consumed] == [("2025-06-18", 1, ConsumptionState.SKIPPED)]
    assert board_records_fake.asked == ["GET /api/board-records/publications"]


async def test_a_seed_whose_log_the_feed_cannot_answer_seeds_nothing(
    running_app, board_records_fake, feed_that_cannot, monkeypatch
) -> None:
    """The log is read before the files: seeded first, the roster would skip nothing, and its next catch-up
    would apply every publication there has been over files that already carry each of them - an old
    chair over a newer one, say."""
    url, raised = feed_that_cannot
    _published(board_records_fake, "2025-06-18")
    board_records_at(monkeypatch, url)

    async with running_app.app_context():
        async with store.LOCK:
            with pytest.raises(raised):
                await feed.seed_if_needed()
        seeded = await store.is_seeded()
        consumed = await roster_service.get_feed_consumptions(feed.CONSUMER)

    assert (seeded, consumed) == (False, [])


# --- the read-back's check: `decisions_since`, `appointments_since` -------------------------------------


def _chair_to_jorn(fake: BoardRecordsFake, on: datetime.date) -> None:
    fake.decide(
        agenda_id=on.isoformat(),
        title="Change the Arbustum chair",
        origin="derived",
        entity_id="arbustum",
        outcome="approved",
        changes=[{"change_type": "ChangeCommitteeChair", "payload": {"project": "arbustum", "chair": "jorn"}}],
    )


async def _chair_read_back(running_app: Any, fake: BoardRecordsFake) -> list[readback.Finding]:
    """The roster seeded, a decision making jorn Arbustum's chair, and the edit that does it read back."""
    async with running_app.app_context():
        roster = await _seeded_with_nothing_published()
    _chair_to_jorn(fake, JUNE)
    read = copy.deepcopy(roster.bodies)
    read["arbustum"].chair = "jorn"
    return readback.findings(roster.bodies, read)


async def test_an_edit_read_back_is_checked_against_the_decisions_over_http(
    running_app, board_records_fake, monkeypatch
) -> None:
    found = await _chair_read_back(running_app, board_records_fake)
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        [row] = await readback.check(found, today=datetime.date(2025, 6, 20))

    assert (row.checked, row.decision_title, row.decision_says_who) == (True, "Change the Arbustum chair", True)
    assert board_records_fake.asked == [
        "GET /api/board-records/decisions?since=2024-06-20",
        "GET /api/board-records/appointments?since=2024-06-20",
    ]


async def test_an_edit_whose_decisions_the_feed_cannot_answer_is_kept_unchecked(
    running_app, board_records_fake, feed_that_cannot, monkeypatch, caplog
) -> None:
    """Kept, unchecked, and logged - not dropped, since the record already holds the edit and it is not read back
    again."""
    url, raised = feed_that_cannot
    found = await _chair_read_back(running_app, board_records_fake)
    board_records_at(monkeypatch, url)

    async with running_app.app_context():
        [row] = await readback.check(found, today=datetime.date(2025, 6, 20))
        [kept] = await roster_service.get_roster_readbacks(10)

    assert (row.checked, row.decision_id) == (False, None)
    assert (kept.checked, kept.body_id) == (False, "arbustum")
    [logged] = [r for r in caplog.records if "could not read the board's decisions" in r.getMessage()]
    assert logged.exc_info is not None and isinstance(logged.exc_info[1], raised)


# --- the import of reporting lines: `decisions_since` ----------------------------------------------------


@pytest.fixture
async def seeded(running_app) -> None:
    """The roster seeded before the url is set: an office with no line, w3crelations, among them."""
    async with running_app.app_context():
        await _seeded_with_nothing_published()


def _line_of_w3crelations(fake: BoardRecordsFake) -> None:
    fake.decide(
        agenda_id=JUNE.isoformat(),
        title="Set the line of w3crelations",
        origin="derived",
        entity_id="w3crelations",
        outcome="approved",
        reports_to="president",
    )


async def test_the_lines_import_previews_over_http(running_app, seeded, board_records_fake, monkeypatch) -> None:
    _line_of_w3crelations(board_records_fake)
    async with running_app.app_context():
        board_records_at(monkeypatch, board_records_fake.url)
        over_http = await line_import.preview()

    imported, _seeded = over_http
    [row] = [row for row in imported.rows if row.office == "w3crelations"]
    assert (row.outcome, row.decision is not None) == (line_import.Outcome.SET, True), "read off the decision"
    assert board_records_fake.asked == ["GET /api/board-records/decisions?since=0001-01-01"]


@pytest.fixture
def saved(monkeypatch) -> list[Any]:
    """Each save of the roster's files, rather than made."""
    found: list[Any] = []

    async def save(*args: Any, **_kwargs: Any) -> None:
        found.append(args)

    monkeypatch.setattr(files, "save", save)
    return found


async def test_an_import_whose_decisions_the_feed_cannot_answer_raises_and_saves_nothing(
    running_app, seeded, feed_that_cannot, saved, monkeypatch
) -> None:
    """Raised before the roster's lock is taken or anything is saved. A feed that does not answer is the
    import's own error, which says the feed is what could not be asked; a refusal is raised as it came."""
    url, raised = feed_that_cannot
    expected = line_import.FeedUnavailableError if raised is service_http.UnavailableError else raised
    board_records_at(monkeypatch, url)

    async with running_app.app_context():
        with pytest.raises(expected):
            await line_import.preview()
        with pytest.raises(expected):
            await line_import.run("dle")

    assert saved == []
    assert not store.LOCK.locked()


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_the_reporting_lines_preview_and_import_answer_503_where_the_feed_cannot_answer(
    running_app, seeded, authenticated_client, saved, monkeypatch, method
) -> None:
    board_records_at(monkeypatch, nowhere())
    client = await authenticated_client("halldor", roles="admin")

    response = await client.open(
        "/api/roster/reporting-lines" if method == "GET" else "/api/roster/import-reporting-lines", method=method
    )

    assert response.status_code == 503
    assert "the board records cannot be asked now: " in await response.get_data(as_text=True)
    assert saved == []


@pytest.mark.parametrize("method", ["GET", "POST"])
async def test_the_reporting_lines_preview_and_import_answer_500_where_the_feed_refuses(
    running_app, seeded, authenticated_client, saved, board_records_fake, monkeypatch, method
) -> None:
    """A refusal is not a feed that will answer if asked again: nothing presents what the feed takes."""
    board_records_fake.refuse()
    board_records_at(monkeypatch, board_records_fake.url)
    client = await authenticated_client("halldor", roles="admin")

    response = await client.open(
        "/api/roster/reporting-lines" if method == "GET" else "/api/roster/import-reporting-lines",
        method=method,
    )

    assert response.status_code == 500
    assert saved == []


# --- the roster's part of the server status page: `publications` ----------------------------------------------


async def test_the_roster_s_status_reads_the_log_over_http(running_app, board_records_fake, monkeypatch) -> None:
    _published(board_records_fake, "2025-06-18")
    board_records_at(monkeypatch, board_records_fake.url)

    async with running_app.app_context():
        answered = wire.Status.model_validate(await status.document())

    assert [(p.meeting, p.sequence, p.state) for p in answered.publications] == [("2025-06-18", 1, "not applied yet")]
    assert answered.publications_error is None
    assert board_records_fake.asked == ["GET /api/board-records/publications"]


async def test_a_status_whose_log_the_feed_cannot_answer_says_why_and_lists_none(
    running_app, feed_that_cannot, monkeypatch
) -> None:
    url, raised = feed_that_cannot
    board_records_at(monkeypatch, url)

    async with running_app.app_context():
        answered = wire.Status.model_validate(await status.document())

    assert answered.publications == []
    assert (answered.publications_error or "").startswith(f"{raised.__name__}: "), answered.publications_error
