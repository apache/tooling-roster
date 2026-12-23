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

"""The read-only switch (`app.read_only`): both ways of turning it on, a write refused before it starts, the jobs that
write held back, the backstops under them, and what waited run once the roster is writable again.

Each refusal is shown beside the same thing let through while the roster is writable, so that an assertion that
nothing happened cannot pass because nothing would have happened anyway."""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import logging
from typing import TYPE_CHECKING, Any

import pytest
from asfauthz.quart import service_callers
from asfauthz.service_identity import AGENDA, ROSTER, sign, tokens

from app import config, mail, read_only, tasks
from app.roster import database, feed, files, notices, readback, store
from app.roster import service as roster_service
from app.roster.tables import ConsumptionState, RosterChange
from tests.fakes.serving import answering

if TYPE_CHECKING:
    import pathlib

    from tests.fakes.board_records import BoardRecordsFake

NO_WORKING_COPY = pytest.mark.parametrize(
    "services",
    [{name: {"url": "http://127.0.0.1:1"} for name in ("agenda", "directory", "board_records")}],
    ids=["no working copy"],
)
"""Every service at a url that refuses, and no working copy: for a test that counts what reads committee-info back,
which the reading at startup would otherwise do too, at a moment of its own."""
REASON = "Copying the database of the roster to a new host; back at 14:00 UTC."


def _banner_from(monkeypatch: pytest.MonkeyPatch, banner: read_only.Banner | None = None) -> None:
    """The banner read from nowhere: for the tests that do not start the app, and so have no database."""

    async def source() -> read_only.Banner:
        return banner or read_only.Banner()

    monkeypatch.setattr(read_only, "_SOURCE", [source])


def _flag_file(text: str = REASON) -> pathlib.Path:
    path = read_only.flag_file()
    path.write_text(text, encoding="utf-8")
    return path


def _writable() -> None:
    read_only.flag_file().unlink()


@pytest.fixture(autouse=True)
def _no_flag_file(app):
    """No file left by a test before this one: the state directory is the suite's."""
    yield
    read_only.flag_file().unlink(missing_ok=True)


# --- the two switches ---------------------------------------------------------------------------------------


async def test_the_roster_is_writable_with_neither_switch(app, monkeypatch) -> None:
    _banner_from(monkeypatch)

    async with app.app_context():
        assert await read_only.state() == read_only.State(read_only=False, message="", by_file=False, by_banner=False)


async def test_the_file_makes_it_read_only_and_its_text_is_the_reason(app, monkeypatch) -> None:
    _banner_from(monkeypatch)
    async with app.app_context():
        _flag_file()
        assert await read_only.refusal() == REASON
        _flag_file("\n")
        assert await read_only.refusal() == read_only.DEFAULT_REASON
        _writable()
        assert await read_only.refusal() is None


async def test_the_banner_alone_makes_it_read_only_and_a_notice_does_not(app, monkeypatch) -> None:
    async with app.app_context():
        _banner_from(monkeypatch, read_only.Banner(REASON, read_only=True))
        assert (await read_only.state()).by_banner
        assert await read_only.refusal() == REASON
        _banner_from(monkeypatch, read_only.Banner("svn maintenance on Friday.", read_only=False))
        assert await read_only.refusal() is None


async def test_a_banner_that_cannot_be_read_refuses_rather_than_lets_a_write_through(app, monkeypatch) -> None:
    async def broken() -> read_only.Banner:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(read_only, "_SOURCE", [broken])

    async with app.app_context():
        with pytest.raises(RuntimeError):
            await read_only.refusal()


async def test_a_notice_is_never_the_reason(app, monkeypatch) -> None:
    """The notice says nothing about why the roster cannot be changed; the file does."""
    _banner_from(monkeypatch, read_only.Banner("svn maintenance on Friday.", read_only=False))
    async with app.app_context():
        _flag_file()
        assert await read_only.refusal() == REASON
        _flag_file("")
        assert await read_only.refusal() == read_only.DEFAULT_REASON


async def test_a_file_that_cannot_be_read_still_makes_it_read_only(app, monkeypatch) -> None:
    """An operator's file made with umask 077 as root: there, but not the roster's to read."""
    _banner_from(monkeypatch)
    async with app.app_context():
        path = _flag_file()
        path.chmod(0)
        try:
            assert await read_only.refusal() == read_only.DEFAULT_REASON
        finally:
            path.chmod(0o644)


async def test_only_the_start_of_a_long_file_is_read(app, monkeypatch) -> None:
    _banner_from(monkeypatch)
    async with app.app_context():
        _flag_file("y" * 5000)
        assert await read_only.refusal() == "y" * 1000


# --- the admin page -----------------------------------------------------------------------------------------


async def _admin(authenticated_client):
    client = await authenticated_client("ops-admin", "admin")
    assert (await client.get("/admin/banner")).status_code == 200
    return client


async def _set(client, message: str, read_only_on: bool, action: str = "save"):
    form = {"message": message, "action": action}
    if read_only_on:
        form["readonly"] = "on"
    return await client.post("/admin/banner", form=form)


@pytest.fixture
def held_work(monkeypatch) -> dict[str, asyncio.Event]:
    """What the page runs once the roster is writable again, recorded rather than run."""
    ran = {name: asyncio.Event() for name in ("feed", "notices", "files")}

    def recorded(name: str):
        async def job() -> None:
            ran[name].set()

        return job

    monkeypatch.setattr(feed, "catch_up", recorded("feed"))
    monkeypatch.setattr(notices, "catch_up", recorded("notices"))
    monkeypatch.setattr(feed, "read_back", recorded("files"))
    return ran


async def test_an_admin_makes_it_read_only_and_writable_again_without_a_deployment(
    running_app, authenticated_client, held_work
) -> None:
    admin = await _admin(authenticated_client)

    assert (await _set(admin, REASON, read_only_on=True)).status_code == 302
    async with running_app.app_context():
        assert await read_only.refusal() == REASON
        assert (await roster_service.get_system_banner()).set_by == "ops-admin"

    # the switch is a POST, and is let through while read-only
    assert (await _set(admin, "", read_only_on=False, action="clear")).status_code == 302
    async with running_app.app_context():
        assert await read_only.refusal() is None


async def test_the_newest_banner_wins_and_earlier_messages_are_offered_again(
    running_app, authenticated_client, held_work
) -> None:
    admin = await _admin(authenticated_client)
    for message in ("first", "second", "first"):
        await _set(admin, message, read_only_on=False)
    await _set(admin, "", read_only_on=False, action="clear")

    async with running_app.app_context():
        assert (await roster_service.get_system_banner()).message == ""
        history = await roster_service.get_system_banner_history()
    assert [row.message for row in history] == ["first", "second"]
    page = await (await admin.get(f"/admin/banner?reuse={history[1].id}")).get_data(as_text=True)
    assert ">second</textarea>" in page
    for reuse in ("-1", "0", "99999999999999999999999"):
        assert (await admin.get(f"/admin/banner?reuse={reuse}")).status_code == 200, reuse


async def test_only_an_admin_sets_the_banner(running_app, authenticated_client) -> None:
    secretary = await authenticated_client("sec-only", "secretary")

    assert (await _set(secretary, REASON, read_only_on=True)).status_code == 403
    async with running_app.app_context():
        assert await roster_service.get_system_banner() is None


async def test_the_banner_is_on_every_page_and_the_status_page_says_why(running_app, authenticated_client) -> None:
    admin = await _admin(authenticated_client)
    await _set(admin, REASON, read_only_on=True)

    page = await (await admin.get("/admin/server-status")).get_data(as_text=True)
    status = await (await admin.get("/admin/server-status")).get_data(as_text=True)

    assert 'id="site-banner"' in page and "site-banner-read-only" in page and "Read-only." in page
    assert REASON in page
    assert "<td>yes, by the banner</td>" in status


async def test_a_notice_is_on_every_page_without_read_only(running_app, authenticated_client, held_work) -> None:
    admin = await _admin(authenticated_client)
    await _set(admin, "svn maintenance on Friday.", read_only_on=False)

    page = await (await admin.get("/admin/server-status")).get_data(as_text=True)

    assert 'id="site-banner"' in page and "svn maintenance on Friday." in page
    assert "site-banner-read-only" not in page and "Read-only." not in page


async def test_the_data_browser_shows_the_banners(running_app, authenticated_client, held_work) -> None:
    admin = await _admin(authenticated_client)
    await _set(admin, REASON, read_only_on=False)

    page = await (await admin.get("/admin/data/systembanner")).get_data(as_text=True)

    assert "Copying the database of the roster" in page


@NO_WORKING_COPY
async def test_making_it_writable_on_the_page_runs_what_was_held_at_once(
    running_app, authenticated_client, held_work
) -> None:
    admin = await _admin(authenticated_client)
    await _set(admin, REASON, read_only_on=True)
    assert not any(ran.is_set() for ran in held_work.values()), "made read-only, it runs nothing"

    await _set(admin, "", read_only_on=False, action="clear")

    await asyncio.wait_for(asyncio.gather(*(ran.wait() for ran in held_work.values())), 5)


async def test_the_banner_is_not_changed_while_the_file_is_there(running_app, authenticated_client) -> None:
    admin = await _admin(authenticated_client)
    async with running_app.app_context():
        _flag_file()

    refused = await _set(admin, "svn maintenance on Friday.", read_only_on=False)

    assert refused.status_code == 409
    async with running_app.app_context():
        assert await roster_service.get_system_banner() is None


async def test_clear_makes_it_writable_whatever_the_box_says(running_app, authenticated_client, held_work) -> None:
    admin = await _admin(authenticated_client)
    await _set(admin, REASON, read_only_on=True)

    await _set(admin, REASON, read_only_on=True, action="clear")

    async with running_app.app_context():
        assert await read_only.refusal() is None


async def test_a_message_over_the_bound_is_refused(running_app, authenticated_client) -> None:
    admin = await _admin(authenticated_client)

    assert (await _set(admin, "x" * 1001, read_only_on=True)).status_code == 422
    async with running_app.app_context():
        assert await roster_service.get_system_banner() is None


async def test_a_page_is_served_when_the_banner_cannot_be_read(running_app, authenticated_client, monkeypatch) -> None:
    admin = await _admin(authenticated_client)

    async def broken() -> read_only.Banner:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(read_only, "_SOURCE", [broken])
    page = await admin.get("/documentation")

    assert page.status_code == 200
    assert 'id="site-banner"' not in await page.get_data(as_text=True)


async def test_the_status_page_says_the_file_made_it_read_only(running_app, authenticated_client) -> None:
    admin = await _admin(authenticated_client)
    async with running_app.app_context():
        _flag_file()

    status = await (await admin.get("/admin/server-status")).get_data(as_text=True)

    assert "<td>yes, by the file</td>" in status


# --- requests -----------------------------------------------------------------------------------------------


async def _switch_on(running_app, authenticated_client, switch: str) -> None:
    if switch == "file":
        async with running_app.app_context():
            _flag_file()
    else:
        await _set(await _admin(authenticated_client), REASON, read_only_on=True)


@pytest.mark.parametrize("switch", ["file", "banner"])
async def test_a_write_is_refused_with_the_reason_before_it_starts(
    running_app, authenticated_client, switch, monkeypatch
) -> None:
    looked: list[bool] = []

    async def check_again() -> readback.LookedAgain:
        looked.append(True)
        return readback.LookedAgain(looked=0, changed=0, unmatched=0)

    monkeypatch.setattr(readback, "check_again", check_again)
    admin = await authenticated_client("ops-admin", "admin")

    async def look_again():
        return await admin.post("/admin/roster/look-again")

    assert (await look_again()).status_code == 200 and looked == [True], "writable, it looks again"

    await _switch_on(running_app, authenticated_client, switch)
    refused = await look_again()

    assert refused.status_code == 503
    assert await refused.get_data(as_text=True) == REASON + "\n"
    assert refused.content_type == "text/plain; charset=utf-8"
    assert looked == [True], "refused before it starts"


async def test_head_and_options_go_on_while_read_only(running_app, authenticated_client) -> None:
    admin = await _admin(authenticated_client)
    async with running_app.app_context():
        _flag_file()

    for method in ("HEAD", "OPTIONS"):
        answer = await admin.open("/admin/server-status", method=method)
        assert answer.status_code != 503, method


def _as_bat_core() -> dict[str, str]:
    return {"Authorization": f"Bearer {sign(service_callers.ring(AGENDA), ROSTER)}"}


@pytest.fixture
async def bat_core(running_app, monkeypatch: pytest.MonkeyPatch):
    """BAT core at `agenda.url`, publishing the keys `_as_bat_core` signs with, and a client with no session."""
    async with running_app.app_context():
        _as_bat_core()  # a key to publish: the ring makes its first when it first signs
        keys = tokens.jwks(service_callers.ring(AGENDA))
    async with answering({tokens.JWKS_PATH: (200, keys)}) as url:
        monkeypatch.setattr(config.get().agenda, "url", url)
        yield running_app.test_client()


async def test_bat_s_refresh_is_answered_without_a_reading_while_read_only(running_app, bat_core, monkeypatch) -> None:
    """BAT's digest asks for a new reading before it sends: let through, and answered as after a reading that could
    not be done - the last reading stays, and `RoleChanges.covered_until` says which reading an answer reaches."""
    reread: list[bool] = []

    async def reading() -> store.Roster:
        reread.append(True)
        return store.Roster(bodies={}, layout=None)

    monkeypatch.setattr(feed, "reread", reading)

    async def refresh():
        return await bat_core.post("/api/roster/refresh", headers=_as_bat_core())

    writable = await refresh()
    assert (writable.status_code, reread) == (200, [True]), "writable, it reads the files again"

    async with running_app.app_context():
        _flag_file()
    answered = await refresh()

    assert answered.status_code == 200
    assert await answered.get_json() is None
    assert reread == [True], "read-only, it does not read them"


async def test_the_draft_of_an_invitation_is_let_through_while_read_only(running_app, authenticated_client) -> None:
    """A preview of the mail, which keeps nothing: refused or answered as while writable, never by the switch."""
    member = await authenticated_client("zed", "secretary")
    draft = {"name": "Nova Person", "email": "nova@example.org", "pmc": False}

    writable = await member.post("/api/roster/record/arbustum/invitations/draft", json=draft)
    async with running_app.app_context():
        _flag_file()
    read_only_answer = await member.post("/api/roster/record/arbustum/invitations/draft", json=draft)

    assert read_only_answer.status_code == writable.status_code
    assert REASON not in await read_only_answer.get_data(as_text=True)


async def test_a_page_whose_first_read_would_seed_says_why_it_cannot(
    running_app, authenticated_client, board_records_fake, monkeypatch
) -> None:
    """The backstop under a GET that writes: the first read of a record never seeded seeds it. 503 with the reason,
    as the gate answers, rather than a 500."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    reader = await authenticated_client("zed")
    async with running_app.app_context():
        _flag_file()

    answer = await reader.get("/api/roster/record")
    page = await reader.get("/")

    assert answer.status_code == 503
    assert await answer.get_data(as_text=True) == REASON + "\n"
    assert page.status_code == 503, "a page, outside the API blueprint, answers it the same"
    assert await page.get_data(as_text=True) == REASON + "\n"
    async with running_app.app_context():
        assert not await store.is_seeded()


LET_THROUGH: list[str] = ["api.draft_invitation", "api.roster_refresh", "client.admin.set_banner"]
"""The routes past the refusal while the roster is read-only: a preview, a reading on demand, and the switch itself.
Listed, so that one is not added unseen."""


def test_the_routes_let_through_while_read_only_are_these_and_no_others(app) -> None:
    let_through = sorted(
        endpoint for endpoint, view in app.view_functions.items() if getattr(view, "let_through", False)
    )

    assert let_through == LET_THROUGH


# --- what writes without a request --------------------------------------------------------------------------


@pytest.fixture
async def in_app(running_app):
    async with running_app.app_context():
        yield


async def test_the_feed_s_catch_up_waits_while_read_only_and_goes_on_after(in_app, monkeypatch) -> None:
    consumed: list[str] = []

    async def consume(consumer: str, _apply: Any) -> None:
        consumed.append(consumer)

    async def seeded() -> None:
        return None

    monkeypatch.setattr(feed, "consume", consume)
    monkeypatch.setattr(feed, "seed_if_needed", seeded)
    monkeypatch.setattr(readback, "check_again", seeded)
    _flag_file()

    await feed.catch_up()
    assert consumed == []

    _writable()
    await feed.catch_up()
    assert consumed == [feed.CONSUMER]


async def _logged(*changes: RosterChange) -> None:
    async with database.session() as session:
        session.add_all(changes)
        await session.commit()


def _committer_joined(uid: str) -> RosterChange:
    return RosterChange(
        body_id="boyau",
        body_kind="pmc",
        body_name="Boyau",
        change="committer-joined",
        uid=uid,
        at=datetime.datetime(2025, 6, 20, 12, 0, tzinfo=datetime.UTC),
    )


@pytest.fixture
def mailed(monkeypatch) -> list[str]:
    """The notices consumer over Boyau, each mail it sends recorded by subject rather than sent."""
    from app.roster.record import Body, Kind, Membership

    sent: list[str] = []
    boyau = Body(
        id="boyau",
        kind=Kind.PMC,
        name="Boyau",
        chair="zulalila",
        site="https://boyau.apache.org/",
        pmc=[Membership(uid="zulalila")],
    )

    async def send_message(email: Any, **_kwargs: Any) -> bool:
        sent.append(email["Subject"])
        return True

    async def load() -> store.Roster:
        return store.Roster(bodies={"boyau": boyau}, layout=None)

    monkeypatch.setattr(mail, "send_message", send_message)
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    return sent


async def test_the_notices_wait_while_read_only_and_go_on_after(in_app, mailed) -> None:
    await _logged(_committer_joined("first"))
    _flag_file()

    await notices.catch_up()
    assert mailed == []
    assert (await roster_service.get_change_cursor(notices.CONSUMER)).applied_through == 0

    _writable()
    await notices.catch_up()
    assert mailed == ["first added to Boyau committers list"]


async def test_the_notices_the_switch_meets_half_way_stop_after_the_last_one_sent(in_app, mailed, monkeypatch) -> None:
    """A notice sent and its place saved, then the switch: the next is neither sent nor its place saved."""
    real = mail.send_message

    async def send_then_switch(email: Any, **kwargs: Any) -> bool:
        sent = await real(email, **kwargs)
        _flag_file()
        return sent

    monkeypatch.setattr(mail, "send_message", send_then_switch)
    await _logged(_committer_joined("first"), _committer_joined("second"))

    await notices.catch_up()

    assert mailed == ["first added to Boyau committers list"]
    cursor = await roster_service.get_change_cursor(notices.CONSUMER)
    assert (cursor.applied_through, cursor.stopped_at, cursor.detail) == (1, None, None)


@NO_WORKING_COPY
async def test_committee_info_is_not_read_back_while_read_only(in_app, monkeypatch) -> None:
    """What a commit heard, or the reading at startup, would read back of an edit made round the roster."""
    reread: list[bool] = []

    async def reading() -> store.Roster:
        reread.append(True)
        return store.Roster(bodies={}, layout=None)

    monkeypatch.setattr(feed, "reread", reading)
    monkeypatch.setattr(config.get().roster, "of_record", True)
    _flag_file()

    await feed.read_back()
    assert reread == []

    _writable()
    await feed.read_back()
    assert reread == [True]


async def test_the_daily_reading_of_the_files_waits_while_read_only(in_app, monkeypatch) -> None:
    ran: list[str] = []

    async def reread() -> None:
        ran.append("reread")

    async def round_trip() -> None:
        ran.append("round trip")

    monkeypatch.setattr(feed, "reread", reread)
    monkeypatch.setattr(files, "round_trip", round_trip)
    _flag_file()

    await tasks.check_roster_against_the_files()
    assert ran == []

    _writable()
    await tasks.check_roster_against_the_files()
    assert ran == ["reread", "round trip"]


async def test_the_record_is_not_saved_while_read_only(in_app) -> None:
    """The backstop under every writer of the record: a write that reached `store.save` all the same."""
    roster = store.Roster(bodies={}, layout=None)
    _flag_file()

    with pytest.raises(read_only.ReadOnlyError, match="Copying the database"):
        await store.save(roster, [], store.Provenance("api"))
    with pytest.raises(read_only.ReadOnlyError):
        await store.log_changes([_committer_joined("first")])
    assert await roster_service.get_roster_changes() == []

    _writable()
    await store.log_changes([_committer_joined("first")])
    assert len(await roster_service.get_roster_changes()) == 1


async def test_committee_info_is_not_committed_while_read_only(in_app, monkeypatch) -> None:
    """The backstop under every commit, past `files.sync`, which wraps whatever else a commit raises."""
    committed: list[str] = []

    class Copy:
        def path(self, _file: Any) -> Any:
            return read_only.flag_file().parent / "nothing-here"

        async def commit(self, _contents: Any, message: str) -> None:
            committed.append(message)

    async def rendered(_roster: Any) -> dict[Any, str]:
        return {files.File.CI_TXT: "changed"}

    monkeypatch.setattr(files.working_copy, "get", Copy)
    monkeypatch.setattr(files, "rendered", rendered)
    monkeypatch.setattr(config.get().roster, "of_record", True)
    roster = store.Roster(bodies={}, layout=None)
    _flag_file()

    with pytest.raises(read_only.ReadOnlyError):
        await files.commit(roster, "by hand")
    with pytest.raises(read_only.ReadOnlyError):
        await files.sync(roster, "by hand")
    assert committed == []

    _writable()
    await files.commit(roster, "by hand")
    assert committed == ["by hand"]


async def test_no_consumption_is_recorded_while_read_only(in_app) -> None:
    _flag_file()

    with pytest.raises(read_only.ReadOnlyError):
        await roster_service.record_feed_consumption(feed.CONSUMER, "2025-06-18", 1, ConsumptionState.SKIPPED, None)

    assert await roster_service.get_feed_consumptions(feed.CONSUMER) == []


async def test_no_decision_is_looked_for_again_while_read_only(in_app, monkeypatch) -> None:
    """Looking again changes the rows read back, and is the last step of the feed's catch-up: one the switch meets
    after its publications stops before it."""
    read: list[bool] = []

    async def since(_since: Any) -> list[Any]:
        read.append(True)
        return []

    monkeypatch.setattr(roster_service, "get_roster_readbacks_since", since)
    _flag_file()

    with pytest.raises(read_only.ReadOnlyError):
        await readback.check_again()
    assert read == []

    _writable()
    await readback.check_again()
    assert read == [True]


async def test_a_feed_catch_up_the_switch_meets_half_way_stops_records_nothing_and_commits_nothing(
    in_app, board_records_fake: BoardRecordsFake, monkeypatch, caplog
) -> None:
    """The file is for while the database is copied: a catch-up that met it half way records nothing of the
    publication it stopped at - not even as failed, which would hold every later meeting behind it - commits
    nothing, and says it is read-only rather than raising."""
    for meeting in ("2025-06-18", "2025-07-16"):
        board_records_fake.publish(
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
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    laid: list[str] = []
    synced: list[str] = []

    async def laid_over(publication: Any, _document: Any) -> tuple[list[str], list[str]]:
        if laid:
            _flag_file()
            await read_only.refuse_to_write()
        laid.append(publication.agenda_id)
        return [], []

    @contextlib.asynccontextmanager
    async def for_update() -> Any:
        yield object()

    async def sync(_roster: Any, message: str) -> None:
        synced.append(message)

    async def seeded() -> None:
        return None

    monkeypatch.setattr(feed, "_laid_over", laid_over)
    monkeypatch.setattr(feed, "seed_if_needed", seeded)
    monkeypatch.setattr(config.get().roster, "of_record", True)
    monkeypatch.setattr(files, "for_update", for_update)
    monkeypatch.setattr(files, "sync", sync)
    caplog.set_level(logging.INFO)

    await feed.catch_up()

    consumed = await roster_service.get_feed_consumptions(feed.CONSUMER)
    assert [(c.agenda_id, c.state) for c in consumed] == [("2025-06-18", ConsumptionState.APPLIED)]
    assert laid == ["2025-06-18"]
    assert synced == []
    [said] = [r for r in caplog.records if "stopped half way" in r.getMessage()]
    assert said.levelno == logging.INFO
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]
