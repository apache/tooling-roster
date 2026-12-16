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

"""The roster's notices: what each change says, to whom, and the consumer's place in the changes."""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from asfauthz.quart import service_http

from app import config, mail
from app.directory import client as directory
from app.roster import database, notices, service, store
from app.roster.record import Body, Kind, Membership
from app.roster.tables import RosterChange
from tests.fakes.serving import nowhere

AT = datetime.datetime(2025, 6, 20, 12, 0, tzinfo=datetime.UTC)


def _change(change: str, uid: str = "newbie", **provenance: Any) -> RosterChange:
    return RosterChange(
        body_id="boyau", body_kind="pmc", body_name="Boyau", change=change, uid=uid, at=AT, **provenance
    )


BOYAU = Body(
    id="boyau",
    kind=Kind.PMC,
    name="Boyau",
    chair="zulalila",
    site="https://boyau.apache.org/",
    pmc=[Membership(uid="zulalila")],
)


@pytest.fixture(autouse=True)
def _the_directory_answers(app, directory_fake, monkeypatch) -> None:
    """The directory answers, and knows nobody: a notice names everybody by uid."""
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)


@pytest.fixture
def board_notices(app, monkeypatch) -> None:
    monkeypatch.setattr(config.get().roster, "board_notices", True)


async def test_a_committer_added_tells_the_private_list_as_whimsy_does(app) -> None:
    notice = await notices.notice_of(
        _change("committer-joined", source="api", by="jorn", vote="https://lists.apache.org/thread/abc"), BOYAU
    )

    assert notice is not None
    assert (notice.to, notice.subject) == ("private@boyau.apache.org", "newbie added to Boyau committers list")
    assert (notice.delivery.cc, notice.delivery.bcc) == ("newbie <newbie@apache.org>", "root@apache.org")
    assert notice.delivery.headers == {"X-For-Root": "yes"}
    assert (notice.sender, notice.delivery.reply_to) == ("jorn <jorn@apache.org>", None), (
        "from them: a list overrides a Reply-To"
    )
    assert "newbie (newbie) was added to the committers of Boyau by jorn (jorn)." in notice.body
    assert "\n  https://lists.apache.org/thread/abc\n" in notice.body
    assert "\n  cn=boyau,ou=project,ou=groups,dc=apache,dc=org;attr=member\n" in notice.body
    assert "Nobody reads replies" not in notice.body, "a reply goes to whoever made the change"


async def test_a_committer_taken_off_by_nobody_in_particular_says_there_is_nobody_to_reply_to(app) -> None:
    notice = await notices.notice_of(_change("committer-left", source="seed"), BOYAU)

    assert notice is not None
    assert notice.subject == "newbie removed from Boyau committers list"
    assert "by an edit to committee-info.txt made round the roster" in notice.body
    assert "The vote" not in notice.body
    assert notice.sender == "Roster Service <donotreply@apache.org>", "the side effect of another process"
    assert notice.body.endswith(f"{mail.no_reply_notice('Roster Service')}\n")


@pytest.mark.parametrize("cause", ["not answering", "refusing"])
async def test_where_the_directory_cannot_be_asked_the_notice_names_everybody_by_uid(app, monkeypatch, cause) -> None:
    """Told all the same: a notice without names says what changed, and one not sent says nothing. A directory that
    refuses the roster is the deployment's error, logged where the roles are read, and not the notice's."""
    if cause == "not answering":
        monkeypatch.setattr(config.get().directory, "url", nowhere())
    else:

        async def refused(_uid: str) -> None:
            raise service_http.RefusedError(401, "Unauthorized")

        monkeypatch.setattr(directory, "find", refused)

    notice = await notices.notice_of(_change("committer-joined", source="api", by="jorn"), BOYAU)

    assert notice is not None
    assert notice.sender == "jorn <jorn@apache.org>"
    assert notice.body.startswith("newbie (newbie) was added to the committers of Boyau by jorn (jorn).\n")


async def test_a_committer_who_left_themselves_is_said_to_have_left(app) -> None:
    """Not "removed from the committers by" themselves: the list reads that nobody took them off."""
    notice = await notices.notice_of(_change("committer-left", source="api", by="newbie"), BOYAU)

    assert notice is not None
    assert (notice.to, notice.subject) == ("private@boyau.apache.org", "newbie left Boyau committers list")
    assert notice.body.startswith("newbie (newbie) left the committers of Boyau.\n")
    assert (notice.sender, notice.delivery.cc) == ("newbie <newbie@apache.org>", "newbie <newbie@apache.org>")


async def test_a_committer_the_chair_took_off_is_said_to_have_been_removed_by_them(app) -> None:
    notice = await notices.notice_of(_change("committer-left", source="api", by="zulalila"), BOYAU)

    assert notice is not None and notice.subject == "newbie removed from Boyau committers list"
    assert notice.body.startswith("newbie (newbie) was removed from the committers of Boyau by zulalila (zulalila).\n")


async def test_a_pmc_member_who_left_themselves_is_noticed_as_whimsy_words_a_drop(board_notices) -> None:
    """The board's [NOTICE] keeps Whimsy's wording, which names who made the change - here, themselves."""
    notice = await notices.notice_of(_change("left", source="api", by="newbie"), BOYAU)

    assert notice is not None and notice.subject == "[NOTICE] newbie (newbie) dropped from Boyau"
    assert notice.body.startswith("On 2025-06-20 newbie (newbie) was dropped from the\nBoyau PMC by newbie (newbie).\n")


async def test_a_pmc_member_is_left_to_whimsy_while_the_switch_is_off(app) -> None:
    assert await notices.notice_of(_change("joined", source="api", by="zulalila"), BOYAU) is None


async def test_a_pmc_member_added_is_noticed_to_the_board_once_the_switch_is_on(board_notices) -> None:
    notice = await notices.notice_of(_change("joined", source="feed", publication="2025-06-18/2"), BOYAU)

    assert notice is not None
    assert notice.to == "board@apache.org, private@boyau.apache.org"
    assert notice.subject == "[NOTICE] newbie (newbie) added to Boyau"
    assert notice.body.startswith(
        "On 2025-06-20 newbie (newbie) was added to the\n"
        "Boyau PMC by the board, by resolution at its meeting of 2025-06-18.\n"
    )
    assert notice.sender == "Roster Service <donotreply@apache.org>"
    assert notice.body.endswith(f"{mail.no_reply_notice('Roster Service')}\n")
    dropped = await notices.notice_of(_change("left", source="api", by="zulalila"), BOYAU)
    assert dropped is not None and dropped.subject == "[NOTICE] newbie (newbie) dropped from Boyau"
    assert dropped.sender == "zulalila <zulalila@apache.org>"
    assert dropped.body.endswith("This is an automated email generated by the Roster Service.\n")


async def test_a_notice_links_to_bat_s_page_of_the_body_where_readers_reach_bat(board_notices, monkeypatch) -> None:
    """At `agenda.public_url`: the roster's own `base.public_url` is not where BAT's pages are."""
    monkeypatch.setattr(config.get().agenda, "public_url", "https://agenda.example.org")
    monkeypatch.setattr(config.get().base, "public_url", "https://roster.example.org")

    notice = await notices.notice_of(_change("joined", source="feed", publication="2025-06-18/2"), BOYAU)

    assert notice is not None
    assert "https://agenda.example.org/committees/boyau" in notice.body
    assert "roster.example.org" not in notice.body


async def test_nothing_but_a_pmcs_people_is_noticed(board_notices) -> None:
    # with a site, so that only its kind keeps it from a private list
    office = Body(
        id="treasurer",
        kind=Kind.EXECUTIVE_OFFICE,
        name="Treasurer",
        holder="kurt",
        site="https://treasurer.apache.org/",
    )
    unlisted = BOYAU.model_copy(update={"id": "nolist", "site": None})

    assert await notices.notice_of(_change("joined"), office) is None, "an advisory committee"
    assert await notices.notice_of(_change("chair", uid="newbie"), BOYAU) is None
    assert await notices.notice_of(_change("committer-joined"), unlisted) is None, "a PMC with no private list known"
    assert await notices.notice_of(_change("committer-joined"), None) is None, "a body the roster no longer has"


async def _logged(*changes: RosterChange) -> None:
    async with database.session() as session:
        session.add_all(changes)
        await session.commit()


async def test_the_consumer_sends_each_notice_once_and_stops_where_the_mail_server_refused(
    running_app, monkeypatch
) -> None:
    sent: list[str] = []
    answer = [False]

    async def send_message(email: Any, **_kwargs: Any) -> bool:
        sent.append(email["Subject"])
        return answer[0]

    async def load() -> Any:
        return store.Roster(bodies={"boyau": BOYAU}, layout=None)

    monkeypatch.setattr(mail, "send_message", send_message)
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    async with running_app.app_context():
        await _logged(
            _change("committer-joined", uid="first"), _change("chair"), _change("committer-joined", uid="second")
        )

        await notices.catch_up()
        refused = await service.get_change_cursor(notices.CONSUMER)
        answer[0] = True
        await notices.catch_up()
        await notices.catch_up()
        through = await service.get_change_cursor(notices.CONSUMER)

    assert sent == ["first added to Boyau committers list"] * 2 + ["second added to Boyau committers list"]
    assert (refused.applied_through, refused.stopped_at is not None) == (0, True)
    assert (through.applied_through, through.stopped_at) == (3, None)


@pytest.fixture
def consumer(running_app, monkeypatch) -> list[tuple[str, dict[str, Any]]]:
    """The notices consumer over Boyau, and Potage - Soupe renamed - with every send it makes recorded."""
    sent: list[tuple[str, dict[str, Any]]] = []

    async def send_message(email: Any, **kw: Any) -> bool:
        sent.append((email["Subject"], {"to": email["To"], **kw}))
        return True

    renamed = Body.model_validate(
        BOYAU.model_dump(mode="json") | {"id": "potage", "name": "Potage", "former": [{"id": "soupe", "name": "Soupe"}]}
    )

    async def load() -> Any:
        return store.Roster(bodies={"boyau": BOYAU, "potage": renamed}, layout=None)

    monkeypatch.setattr(mail, "send_message", send_message)
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    return sent


async def test_a_pmc_established_with_its_members_is_not_noticed_member_by_member(
    running_app, consumer, board_notices
) -> None:
    """Its founders are the board's own decision; one added at a later meeting is noticed."""
    founding = {"source": "feed", "publication": "2025-06-18/1"}
    async with running_app.app_context():
        await _logged(
            _change("established", uid="zulalila", **founding),
            _change("joined", uid="zulalila", **founding),
            _change("joined", uid="second", **founding),
            _change("joined", uid="later", source="feed", publication="2025-07-16/1"),
        )
        await notices.catch_up()

    assert [subject for subject, _ in consumer] == ["[NOTICE] later (later) added to Boyau"]


async def test_a_change_to_a_body_renamed_since_is_told_under_the_name_it_has_now(running_app, consumer) -> None:
    soupe, gone = _change("committer-joined", source="api", by="jorn"), _change("committer-joined")
    soupe.body_id, gone.body_id = "soupe", "gone-since"
    async with running_app.app_context():
        await _logged(soupe, gone)
        await notices.catch_up()

    assert [subject for subject, _ in consumer] == ["newbie added to Potage committers list"]
    assert consumer[0][1] == {"to": "private@boyau.apache.org", "partial": True}, "a relay's partial refusal is sent"


async def test_a_relay_that_raises_stops_the_consumer_and_says_why(running_app, monkeypatch) -> None:
    async def down(*_args: Any, **_kwargs: Any) -> bool:
        raise ConnectionError("relay down")

    async def load() -> Any:
        return store.Roster(bodies={"boyau": BOYAU}, layout=None)

    monkeypatch.setattr(mail, "send_message", down)
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    async with running_app.app_context():
        await _logged(_change("committer-joined"))
        await notices.catch_up()
        cursor = await service.get_change_cursor(notices.CONSUMER)

    assert (cursor.applied_through, cursor.detail) == (0, "ConnectionError: relay down")


async def test_with_nowhere_to_send_a_notice_nothing_is_kept_for_later(running_app, monkeypatch) -> None:
    """An instance without mail tells nobody; mail configured later does not send it the backlog."""

    async def never(*_args: Any, **_kwargs: Any) -> bool:
        raise AssertionError("sent")

    async def load() -> Any:
        return store.Roster(bodies={"boyau": BOYAU}, layout=None)

    monkeypatch.setattr(mail, "send_message", never)
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().base, "dev_mode", False)
    assert config.get().smtp is None
    async with running_app.app_context():
        await _logged(_change("committer-joined"))
        await notices.catch_up()
        cursor = await service.get_change_cursor(notices.CONSUMER)

    assert (cursor.applied_through, cursor.stopped_at) == (1, None)
