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

"""The roster's own feed: what changed in it, logged as it is saved, and announced."""

from __future__ import annotations

import asyncio
import re

import pytest

from app import config
from app.roster import change_feed, changes, feed, service, store
from app.roster.change_feed import What
from app.roster.record import Body, Former, Kind, Membership


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published, for the read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


def _said(rows) -> list[tuple[str, str, str | None]]:
    return [(row.body_id, row.change, row.uid or row.detail) for row in rows]


def _arbustum(**fields) -> Body:
    return Body(id="arbustum", kind=Kind.PMC, name="Arbustum", **fields)


def test_a_body_new_to_the_roster_is_established_with_its_people() -> None:
    new = _arbustum(chair="bt", pmc=[Membership(uid="bt")], committers=[Membership(uid="coder")])

    assert _said(change_feed.between(None, new)) == [
        ("arbustum", What.ESTABLISHED, None),
        ("arbustum", What.CHAIR, "bt"),
        ("arbustum", What.JOINED, "bt"),
        ("arbustum", What.COMMITTER_JOINED, "coder"),
    ]


def test_who_joined_and_who_left_is_read_off_the_current_memberships() -> None:
    old = _arbustum(pmc=[Membership(uid="bt"), Membership(uid="leaving")], committers=[Membership(uid="coder")])
    new = _arbustum(
        pmc=[Membership(uid="bt"), Membership(uid="leaving", left="2025-06-18"), Membership(uid="newbie")],
        committers=[],
    )

    assert _said(change_feed.between(old, new)) == [
        ("arbustum", What.LEFT, "leaving"),
        ("arbustum", What.JOINED, "newbie"),
        ("arbustum", What.COMMITTER_LEFT, "coder"),
    ]


def test_a_body_ended_and_a_chair_vacated_are_said() -> None:
    old = _arbustum(chair="bt")
    new = _arbustum(retired="2025-06-18")

    assert _said(change_feed.between(old, new)) == [("arbustum", What.ENDED, None), ("arbustum", What.CHAIR, None)]


def _ended(rows) -> list[str | None]:
    return [row.detail for row in rows if row.change == What.ENDED]


def test_a_body_merged_into_another_names_it_where_it_ended() -> None:
    """So a reader of the log can tell a merge from a termination without fetching the body."""
    new = _arbustum(retired="2025-06-18", merged_into="boyau")

    assert _ended(change_feed.between(_arbustum(), new)) == ["boyau"]


def test_a_body_retired_to_the_attic_names_nothing_where_it_ended() -> None:
    assert _ended(change_feed.between(_arbustum(), _arbustum(retired="2025-06-18"))) == [None]


async def test_a_merge_is_served_with_its_target_by_the_change_log(seeded, authenticated_client) -> None:
    changes.terminate(seeded.bodies, project="arbustum", on="2025-06-18", merged_into="boyau")
    await store.save(seeded, [store.Change("arbustum", "merged into boyau")], store.Provenance("feed"))
    secretary = await authenticated_client("dle", roles="secretary")

    log = await (await secretary.get("/api/roster/changes")).get_json()

    assert [(entry["body_id"], entry["detail"]) for entry in log if entry["change"] == "ended"] == [
        ("arbustum", "boyau")
    ]


def test_a_committee_that_became_an_office_ended_as_a_committee() -> None:
    """Said in the committee's kind, which is what the directory acts on: its chair leaves cn=pmc-chairs."""
    old = _arbustum(chair="bt")
    new = Body(id="arbustum", kind=Kind.ADDITIONAL_OFFICE, name="Arbustum", holder="bt", office_since="2025-06-18")

    rows = change_feed.between(old, new)

    assert _said(rows) == [
        ("arbustum", What.ENDED, None),
        ("arbustum", What.CHAIR, None),
        ("arbustum", What.HOLDER, "bt"),
    ]
    assert rows[0].body_kind == str(Kind.PMC)


def test_an_unchanged_body_changes_nothing() -> None:
    body = _arbustum(chair="bt", pmc=[Membership(uid="bt")])

    assert change_feed.between(body, body.model_copy(deep=True)) == []


def test_a_rename_is_a_rename_and_not_a_body_established() -> None:
    """The body moves to its new id; compared with nothing there, it would read as new, its PMC joining
    a group LDAP already has under the old name."""
    old = _arbustum(pmc=[Membership(uid="bt")])
    new = Body(
        id="treeish",
        kind=Kind.PMC,
        name="Treeish",
        pmc=[Membership(uid="bt")],
        former=[Former(id="arbustum", name="Arbustum")],
    )

    rows = change_feed.changes({"arbustum": old}, {"treeish": new}, {"treeish"}, {"arbustum"})

    assert _said(rows) == [("treeish", What.RENAMED, "arbustum")]


@pytest.fixture
async def seeded(running_app):
    async with running_app.app_context():
        async with store.LOCK:
            yield await feed.ensure_seeded()


async def test_the_first_reading_of_the_files_is_where_the_roster_starts(seeded) -> None:
    """Every body in the files would otherwise be announced as established, and the directory would
    square LDAP with the whole Foundation at once."""
    assert await service.get_roster_changes() == []


async def test_a_change_saved_is_logged_and_announced(seeded, monkeypatch) -> None:
    announced: list[str] = []

    async def announce() -> None:
        announced.append("announced")

    monkeypatch.setattr(change_feed, "announce", announce)
    changes.add_committer(seeded.bodies["arbustum"], "coder", "2025-06-18")

    await store.save(seeded, [store.Change("arbustum", "coder joined")], store.Provenance("api", by="dle"))

    assert _said(await service.get_roster_changes()) == [("arbustum", What.COMMITTER_JOINED, "coder")]
    assert announced == ["announced"]


async def test_a_save_that_changes_nothing_announces_nothing(seeded, monkeypatch) -> None:
    announced: list[str] = []

    async def announce() -> None:
        announced.append("announced")

    monkeypatch.setattr(change_feed, "announce", announce)

    await store.save(seeded, [store.Change("arbustum", "nothing")], store.Provenance("api", by="dle"))

    assert announced == []


def test_committers_the_record_does_not_track_are_not_a_body_with_none() -> None:
    """The files never carry committers: read as none, every committer would be said to have left."""
    old = _arbustum(committers=[Membership(uid="coder")])

    assert change_feed.between(old, _arbustum(committers=None)) == []


def test_a_current_body_gone_from_the_files_without_a_rename_has_ended() -> None:
    gone = _arbustum(chair="bt")

    rows = change_feed.changes({"arbustum": gone}, {}, set(), {"arbustum"})

    assert _said(rows) == [("arbustum", What.ENDED, None)]


def test_a_seat_on_a_board_the_record_does_not_have_is_said_all_the_same() -> None:
    """Without the directors table there is no board in the record, and cn=board still follows."""
    from app.actions.board_record_client import DIRECTOR_SEATS

    document = {
        "appointments": [
            {"office": DIRECTOR_SEATS, "person": "jane", "verb": "appointed"},
            {"office": DIRECTOR_SEATS, "person": "jroe", "verb": "resigned"},
            {"office": DIRECTOR_SEATS, "person": "kim", "verb": "reappointed"},
            {"office": "treasurer", "person": "kurt", "verb": "appointed"},
        ]
    }

    assert _said(change_feed.board_seats(document)) == [
        ("board", What.JOINED, "jane"),
        ("board", What.LEFT, "jroe"),
        ("board", What.JOINED, "kim"),
    ]


async def test_an_import_of_reporters_history_announces_nothing(seeded) -> None:
    """What it fills in is the record catching up on the past, not a change to carry into LDAP."""
    changes.add_committer(seeded.bodies["arbustum"], "coder", "before-tracking")

    await store.save(seeded, [store.Change("arbustum", "imported")], store.Provenance("import", by="dle"))

    assert await service.get_roster_changes() == []


async def test_without_a_publish_url_the_consumers_are_woken_in_the_background(running_app, monkeypatch) -> None:
    """The way production takes: whoever changed the roster holds its lock, and is not kept waiting
    on LDAP or on the mail server."""
    from app.roster import notices

    woken: list[str] = []

    async def catch_up() -> None:
        woken.append("directory")

    async def mail() -> None:
        woken.append("notices")

    monkeypatch.setattr(change_feed, "WOKEN", {"directory": catch_up, notices.CONSUMER: mail})

    async with running_app.app_context():
        before = set(running_app.background_tasks)
        await change_feed.announce()
        assert woken == [], "not awaited"
        await asyncio.gather(*(set(running_app.background_tasks) - before))

    assert woken == ["directory", "notices"]


async def test_the_hourly_task_catches_the_notices_up_too(monkeypatch) -> None:
    """The directory runs apart, and catches up on the roster's own topic: the roster's hour wakes only its own."""
    from app import tasks
    from app.roster import notices, roles

    woken: list[str] = []

    async def roster() -> None:
        woken.append("roster")

    async def mail() -> None:
        woken.append("notices")

    async def held() -> None:
        pass

    monkeypatch.setattr(feed, "catch_up", roster)
    monkeypatch.setattr(notices, "catch_up", mail)
    monkeypatch.setattr(roles, "refresh", held)

    await tasks.catch_up_and_read_the_roles_again()

    assert woken == ["roster", "notices"]


async def test_a_merge_the_board_records_feed_lays_over_the_roster_names_its_target(seeded) -> None:
    decision = {
        "title": "Terminate Boyau",
        "actions": [
            {"verb": "terminate", "project": "boyau", "destination": {"kind": "project", "project": "arbustum"}}
        ],
    }
    made, _vacated, refused = feed.apply_document(seeded, {"meeting": "2025-06-18", "decisions": [decision]})
    assert refused == []

    await store.save(seeded, made, store.Provenance("feed"))

    ended = [row for row in await service.get_roster_changes() if row.change == What.ENDED]
    assert [(row.body_id, row.detail) for row in ended] == [("boyau", "arbustum")]


_BOYAU_YAML = "  boyau:\n    :name: Boyau\n"


async def test_a_merge_read_from_the_files_names_its_target(running_app) -> None:
    """Before the flip the files are where a body ends, by hand or by Whimsy: its lines go from
    committee-info.txt, and the yaml says when it retired and what took its works on."""
    from app.roster import working_copy

    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        txt_path = working_copy.get().path(working_copy.File.CI_TXT)
        yaml_path = working_copy.get().path(working_copy.File.CI_YAML)
        text = txt_path.read_text(encoding="utf-8")
        yaml = yaml_path.read_text(encoding="utf-8")
        assert _BOYAU_YAML in yaml
        # its section 3 entry with the members under it, then its lines in section 1 and the schedule
        ended_text = re.sub(r"\* Boyau .*\n(?:    .*\n)*", "", text)
        ended_text = "".join(line for line in ended_text.splitlines(keepends=True) if "Boyau" not in line)
        ended_yaml = yaml.replace(_BOYAU_YAML, _BOYAU_YAML + "    :retired: 2025-06-18\n    :merged_into: arbustum\n")
        txt_path.write_text(ended_text, encoding="utf-8")
        yaml_path.write_text(ended_yaml, encoding="utf-8")

        await feed.reread()

        ended = [row for row in await service.get_roster_changes() if row.change == What.ENDED]
    assert [(row.body_id, row.detail) for row in ended] == [("boyau", "arbustum")]
