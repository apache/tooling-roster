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

"""The read-only switch (`app.read_only`) and the work under way when it comes on: a write of the record through the
API, over the real working copy and svn, with the switch turned on just before its commit and just after it; the
admin's switch waiting for the writes under way, and the status page saying which are; the file deciding while the
database cannot be read; and the backstops of the invitations and of the feed's error paths.

`tests/roster/test_read_only.py` has the switches themselves, the gate, and the jobs held."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import TYPE_CHECKING, Any

import pytest

from app import config, mail, read_only
from app.directory import client as directory
from app.roster import feed, files, invitations, notices, store
from app.roster import roles as roster_roles
from app.roster import service as roster_service
from app.roster import working_copy as roster_files
from app.roster.record import Body, Kind, Membership
from app.roster.tables import Invitation
from tests.fakes.serving import Answer
from tests.roster import round_the_roster
from tests.roster.conftest import svn

if TYPE_CHECKING:
    import pathlib

    from app.loop_lock import LoopLock

REASON = "Copying the database of the roster to a new host; back at 14:00 UTC."

committee_info = round_the_roster.committee_info
"""The roster of record over its working copy: a fixture, which pytest finds by its name."""


def _flag_file(text: str = REASON) -> pathlib.Path:
    path = read_only.flag_file()
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _no_flag_file(app):
    """No file left by a test before this one: the state directory is the suite's."""
    yield
    read_only.flag_file().unlink(missing_ok=True)


def _errors(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]


# --- a write of the record, under way when the switch comes on -------------------------------------------


@pytest.fixture
def _the_services_answer(app, board_records_fake, directory_fake, monkeypatch) -> None:
    """The feed answers with nothing published, for the first read that seeds the roster; the directory knows the
    people the writes name, and answers each admin group empty."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    for uid in ("dle", "jorn", "bt"):
        directory_fake.add(uid, uid)
    for group in directory.ADMIN_GROUPS:
        directory_fake.groups[group] = Answer(200, "application/json", [])


@pytest.fixture
async def secretary(running_app, _the_services_answer, committee_info, authenticated_client):
    """The Secretary, signed in, over the roster of record (`committee_info`), with the roles read."""
    async with running_app.app_context():
        await roster_roles.refresh()
    return await authenticated_client("dle", roles="secretary")


def _revision(working_copy_path: pathlib.Path) -> str:
    return svn("svnversion", str(working_copy_path / "committers"))


def _jorn_joined() -> dict[str, str]:
    return {"uid": "jorn", "joined": "2025-01-01"}


async def test_a_write_whose_commit_landed_before_the_switch_is_saved_in_the_record(
    running_app, secretary, working_copy: pathlib.Path, caplog
) -> None:
    """The switch comes on right after svn took the commit: the record is saved all the same, so that svn never says
    a change the record does not, and the write answers as it would have."""
    the_files = roster_files.get()
    commit = the_files.commit

    async def then_the_switch(contents: Any, message: str) -> None:
        await commit(contents, message)
        _flag_file()

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(the_files, "commit", then_the_switch)
        added = await secretary.post("/api/roster/record/arbustum/pmc", json=_jorn_joined())

    assert added.status_code == 200, await added.get_data(as_text=True)
    async with running_app.app_context():
        assert "jorn" in (await store.load()).bodies["arbustum"].members()
    assert "jorn" in (working_copy / "committers" / "board" / "committee-info.txt").read_text(encoding="utf-8")
    assert _errors(caplog) == []


async def test_a_write_the_switch_meets_before_its_commit_commits_nothing_and_says_why(
    running_app, secretary, working_copy: pathlib.Path, caplog
) -> None:
    """The request passed the gate, and the switch came on before its commit: 503 with the reason, nothing in svn,
    nothing in the record, and nothing logged as a failure."""
    the_files = roster_files.get()
    for_update = the_files.for_update

    @contextlib.asynccontextmanager
    async def then_the_switch() -> Any:
        async with for_update() as head:
            _flag_file()
            yield head

    before = _revision(working_copy)
    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(the_files, "for_update", then_the_switch)
        refused = await secretary.post("/api/roster/record/arbustum/pmc", json=_jorn_joined())

    assert refused.status_code == 503
    assert await refused.get_data(as_text=True) == REASON + "\n"
    assert _revision(working_copy) == before
    async with running_app.app_context():
        assert "jorn" not in (await store.load()).bodies["arbustum"].members()
    assert _errors(caplog) == []


# --- the admin's switch waits for the writes under way --------------------------------------------------


async def _admin(authenticated_client):
    return await authenticated_client("ops-admin", "admin")


@pytest.mark.parametrize(
    "lock", [store.LOCK, notices.LOCK, invitations.INVITING], ids=["record", "notices", "invitation"]
)
async def test_the_switch_takes_effect_once_the_write_under_way_is_done(
    running_app, authenticated_client, lock: LoopLock
) -> None:
    admin = await _admin(authenticated_client)
    form = {"message": REASON, "readonly": "on", "action": "save"}

    await lock.acquire()
    try:
        saving = asyncio.ensure_future(admin.post("/admin/banner", form=form))
        await asyncio.sleep(0.3)
        assert not saving.done(), "the switch waits while the write holds its lock"
        async with running_app.app_context():
            assert await roster_service.get_system_banner() is None
    finally:
        lock.release()

    assert (await asyncio.wait_for(saving, 5)).status_code == 302
    async with running_app.app_context():
        assert await read_only.refusal() == REASON


async def test_a_notice_does_not_wait_for_the_writes_under_way(running_app, authenticated_client) -> None:
    """Only making it read-only waits: a notice, or making it writable, cuts nothing off."""
    admin = await _admin(authenticated_client)
    await store.LOCK.acquire()
    try:
        saved = await asyncio.wait_for(
            admin.post("/admin/banner", form={"message": "svn maintenance on Friday.", "action": "save"}), 5
        )
    finally:
        store.LOCK.release()

    assert saved.status_code == 302


async def test_the_status_page_says_which_writes_are_under_way(running_app, authenticated_client) -> None:
    """For an operator who made it read-only by the file, which cannot wait for a lock: copy once it says none."""
    admin = await _admin(authenticated_client)

    async def under_way() -> str:
        status = await (await admin.get("/admin/server-status")).get_data(as_text=True)
        banner = await (await admin.get("/admin/banner")).get_data(as_text=True)
        assert "Writes under way: " in banner
        return status

    await store.LOCK.acquire()
    try:
        assert "<td>the record</td>" in await under_way()
    finally:
        store.LOCK.release()
    assert "<td>none</td>" in await under_way()


# --- the file, while the database cannot be read ---------------------------------------------------------


async def test_the_file_decides_without_the_database(running_app, authenticated_client, monkeypatch, caplog) -> None:
    """While the database is copied a read of it may fail: with the file there, the banner is shown, a write is
    refused with the reason, and a job is held quietly, all without asking the database."""
    admin = await _admin(authenticated_client)

    async def broken() -> read_only.Banner:
        raise RuntimeError("database is locked")

    consumed: list[str] = []

    async def consume(consumer: str, _apply: Any) -> None:
        consumed.append(consumer)

    monkeypatch.setattr(read_only, "_SOURCE", [broken])
    monkeypatch.setattr(feed, "consume", consume)
    async with running_app.app_context():
        _flag_file()

    page = await (await admin.get("/documentation")).get_data(as_text=True)
    refused = await admin.post("/admin/roster/look-again")
    async with running_app.app_context():
        await feed.catch_up()

    assert 'id="site-banner"' in page and REASON in page
    assert (refused.status_code, await refused.get_data(as_text=True)) == (503, REASON + "\n")
    assert consumed == []
    assert _errors(caplog) == []


async def test_without_the_file_a_database_that_cannot_be_read_still_refuses(running_app, monkeypatch) -> None:
    async def broken() -> read_only.Banner:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(read_only, "_SOURCE", [broken])
    async with running_app.app_context():
        with pytest.raises(RuntimeError):
            await read_only.refuse_to_write()


# --- the invitations ----------------------------------------------------------------------------------------

BOYAU = Body(
    id="boyau",
    kind=Kind.PMC,
    name="Boyau",
    chair="zulalila",
    site="https://boyau.apache.org/",
    pmc=[Membership(uid="zulalila")],
)


def _invitation() -> Invitation:
    return Invitation(
        id="inv-0123456789abcdef", body_id="boyau", name="Nova Person", email="nova@example.org", by="zed"
    )


async def test_no_invitation_is_sent_or_kept_while_read_only(running_app, monkeypatch) -> None:
    sent: list[str] = []

    async def deliver(email: Any) -> dict[str, Any]:
        sent.append(email["Subject"])
        return {}

    monkeypatch.setattr(mail, "deliver", deliver)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    async with running_app.app_context():
        _flag_file()
        with pytest.raises(read_only.ReadOnlyError):
            await invitations.invite(_invitation(), BOYAU, "zed")
        assert sent == []
        assert await invitations.of_body("boyau") == []

        read_only.flag_file().unlink()
        await invitations.invite(_invitation(), BOYAU, "zed")
        assert len(sent) == 1
        assert [kept.state for kept in await invitations.of_body("boyau")] == ["invited"]


async def test_no_invitation_is_moved_on_while_read_only(running_app, monkeypatch) -> None:
    monkeypatch.setattr(config.get(), "smtp", None)
    monkeypatch.setattr(config.get().base, "dev_mode", False)
    async with running_app.app_context():
        await invitations.invite(_invitation(), BOYAU, "zed")
        _flag_file()

        with pytest.raises(read_only.ReadOnlyError):
            await invitations.withdraw("inv-0123456789abcdef", "boyau")

        assert [kept.state for kept in await invitations.of_body("boyau")] == ["invited"]


# --- the feed's error paths ---------------------------------------------------------------------------------


async def test_a_commit_after_a_feed_failure_that_meets_the_switch_is_not_a_failure(
    running_app, board_records_fake, monkeypatch, caplog
) -> None:
    """The catch-up commits what the record renders though the feed failed; the switch coming on then stops it
    quietly, rather than being logged as a commit that failed."""
    board_records_fake.publish(
        {
            "schema": {"major": 2, "minor": 1},
            "meeting": "2025-06-18",
            "origin": "derived",
            "published": "2025-06-18T21:30:00Z",
            "sequence": 1,
            "decisions": [],
            "appointments": [],
        }
    )
    board_records_fake.unavailable("document")
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().roster, "of_record", True)

    @contextlib.asynccontextmanager
    async def for_update() -> Any:
        _flag_file()
        yield store.Roster(bodies={}, layout=None)

    async def seeded() -> None:
        return None

    monkeypatch.setattr(files, "for_update", for_update)
    monkeypatch.setattr(feed, "seed_if_needed", seeded)
    caplog.set_level(logging.INFO)

    async with running_app.app_context():
        await feed.catch_up()

    assert _errors(caplog) == []
    assert [r for r in caplog.records if "stopped half way" in r.getMessage()]


async def test_a_read_back_the_switch_meets_is_not_a_failure(running_app, monkeypatch, caplog) -> None:
    async def reread() -> store.Roster:
        _flag_file()
        await read_only.refuse_to_write()
        return store.Roster(bodies={}, layout=None)

    monkeypatch.setattr(feed, "reread", reread)
    monkeypatch.setattr(config.get().roster, "of_record", True)

    async with running_app.app_context():
        await feed.read_back()

    assert _errors(caplog) == []
