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
"""The roster's pages (`app.client.bodies`): every current body on the home page, grouped by kind; one body's page with
its facts and the places its islands draw in; and the two routes those islands ask for people - the directory's
accounts searched, and the uids a page holds named."""

from __future__ import annotations

import html
import re

import asfquart
import pytest

from app import config
from app.client import bodies
from app.roster import roles

KNOWN = {"bt": "Brian T. Torphic", "kurt": "Kurt McCullough", "dle": "Đồng Lễ"}
"""The directory's accounts: bt's name is not the one committee-info writes, Brian Torphic, so a page that names him
says whose name it took."""


@pytest.fixture(autouse=True)
def _the_services_answer(app, board_records_fake, directory_fake, monkeypatch) -> None:
    """The feed answers, with nothing published, for the first read that seeds the record; the directory knows
    `KNOWN`, and nobody else."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    for uid, name in KNOWN.items():
        directory_fake.add(uid, name)

    async def held() -> None:
        return None

    # the readers' roles are the test login's: the reading of the directory at startup would know only `KNOWN`
    monkeypatch.setattr(roles, "refresh", held)


async def _not_a_member(client) -> None:
    """The session as OAuth gives it to a committer who is not an ASF member, chairs no PMC and is not root."""
    async with client.session_transaction() as session:
        stored = dict(session[asfquart.APP.app_id])
        stored.update(isMember=False, isChair=False, isRoot=False)
        session[asfquart.APP.app_id] = stored


def _with_the_record_changed(monkeypatch, change) -> None:
    """The record as the pages read it, with `change` made to it first."""
    reading = bodies._record

    async def changed():
        record = await reading()
        change(record)
        return record

    monkeypatch.setattr(bodies, "_record", changed)


async def _page(client, path: str) -> tuple[int, str]:
    response = await client.get(path)
    return response.status_code, await response.get_data(as_text=True)


async def test_home_lists_every_current_body_by_kind_each_linking_to_its_page(authenticated_client) -> None:
    status, page = await _page(await authenticated_client("eve", "admin"), "/")

    assert status == 200
    headings = [html.unescape(found) for found in re.findall(r'<h2 class="h4 mb-0" id="group-\d+">([^<]+)</h2>', page)]
    assert headings == [
        "The board",
        "Executive officers",
        "Additional officers",
        "Board committees",
        "President's committees",
        "Project Management Committees",
    ]
    assert '<a href="/bodies/arbustum">Arbustum</a>' in page
    assert '<a href="/bodies/treasurer">Treasurer</a>' in page


async def test_home_names_who_holds_each_seat_as_the_directory_does_and_as_the_files_do_otherwise(
    authenticated_client,
) -> None:
    _, page = await _page(await authenticated_client("eve", "admin"), "/")

    row = page[page.index('<a href="/bodies/arbustum">') :].split("</tr>")[0]
    assert '<span class="bat-person-name">Brian T. Torphic</span>' in row, "the directory's name before the files'"
    assert '<span class="bat-person-uid">bt</span>' in row
    # the directory has no account for nozer: the name committee-info writes
    legal = page[page.index('<a href="/bodies/legal">') :].split("</tr>")[0]
    assert html.unescape(legal).count("Noëlle Özer") == 1
    assert '<span class="bat-person-uid">nozer</span>' in legal


@pytest.mark.parametrize("roles_held", ["", "secretary", "admin"])
async def test_home_lists_the_bodies_to_every_reader_whatever_their_role(authenticated_client, roles_held) -> None:
    status, page = await _page(await authenticated_client("zed", roles_held), "/")

    assert status == 200
    assert '<a href="/bodies/arbustum">Arbustum</a>' in page


async def test_the_pages_are_for_whom_the_routes_answer_the_record(authenticated_client) -> None:
    """An ASF member, a PMC chair or root, as the roster's routes and BAT's committee pages ask (`require_authorized`):
    somebody else signed in would get a page whose every island is refused."""
    client = await authenticated_client("zed")
    await _not_a_member(client)

    home_status, home = await _page(client, "/")
    body_status, _ = await _page(client, "/bodies/arbustum")
    record = await client.get("/api/roster/record/arbustum")

    assert (home_status, body_status, record.status_code) == (403, 403, 403)
    assert 'data-testid="unauthorized"' in home
    assert "/bodies/" not in home


async def test_an_ended_body_is_left_off_the_home_page_and_says_so_on_its_own(
    authenticated_client, monkeypatch
) -> None:
    def ended(record) -> None:
        record.bodies["arbustum"] = record.bodies["arbustum"].model_copy(
            update={"current": False, "retired": "2025-03"}
        )

    _with_the_record_changed(monkeypatch, ended)
    client = await authenticated_client("eve", "admin")

    _, home = await _page(client, "/")
    status, page = await _page(client, "/bodies/arbustum")

    assert "/bodies/arbustum" not in home
    assert status == 200
    assert re.search(r"<dt>Ended</dt>\s*<dd>\s*<span class=\"bat-roster-day\">2025-03</span>", page)


@pytest.mark.parametrize(("site", "linked"), [("https://arbustum.apache.org/", True), ("javascript:alert(1)", False)])
async def test_a_site_is_linked_only_where_it_is_a_web_address(authenticated_client, monkeypatch, site, linked) -> None:
    def sited(record) -> None:
        record.bodies["arbustum"] = record.bodies["arbustum"].model_copy(update={"site": site})

    _with_the_record_changed(monkeypatch, sited)

    _, page = await _page(await authenticated_client("eve", "admin"), "/bodies/arbustum")

    assert (f'href="{site}"' in page) is linked
    assert "<dt>Site</dt>" in page if linked else "<dt>Site</dt>" not in page


async def test_home_offers_somebody_signed_out_a_sign_in_and_no_bodies(running_app) -> None:
    status, page = await _page(running_app.test_client(), "/")

    assert status == 200
    assert "/bodies/" not in page
    assert "Sign in" in page


async def test_a_body_s_page_says_who_holds_it_and_has_a_place_for_each_list(authenticated_client) -> None:
    status, page = await _page(await authenticated_client("eve", "admin"), "/bodies/arbustum")

    assert status == 200
    assert 'data-record-id="arbustum"' in page
    assert re.search(
        r"<dt>Chair</dt>\s*<dd>\s*<span class=\"bat-person\">\s*<span class=\"bat-person-name\">Brian", page
    )
    assert '<div id="roster-pmc" data-committee="PMC"></div>' in page
    assert '<div id="roster-committers"></div>' in page
    assert '<div id="roster-invitations"></div>' in page
    assert '<div id="roster-history"></div>' in page


@pytest.mark.parametrize(
    ("body_id", "label", "circle"),
    [("treasurer", "Holder", None), ("legal", "Chair", "committee"), ("board", "Chair", "committee")],
    ids=["an office", "a board committee", "the board"],
)
async def test_each_kind_of_body_has_the_lists_it_keeps(authenticated_client, body_id, label, circle) -> None:
    """An office has a holder and no committers, and an advisory committee only where it has one, or the reader may
    start one; a committee's and the board's list is its members."""
    _, page = await _page(await authenticated_client("zed"), f"/bodies/{body_id}")

    assert f"<dt>{label}</dt>" in page
    assert "roster-committers" not in page
    if circle is None:
        assert "roster-pmc" not in page
    else:
        assert f'<div id="roster-pmc" data-committee="{circle}"></div>' in page


@pytest.mark.parametrize(("uid", "roles_held"), [("dle", "secretary"), ("eve", "admin"), ("kurt", "")])
async def test_whoever_may_start_an_office_s_advisory_committee_has_its_card(
    authenticated_client, uid, roles_held
) -> None:
    """The Secretary, an admin, and the office's holder - kurt, the Treasurer - as the route that adds to it allows."""
    _, page = await _page(await authenticated_client(uid, roles_held), "/bodies/treasurer")

    assert '<div id="roster-pmc" data-committee="advisory committee"></div>' in page


async def test_a_body_the_record_does_not_hold_is_the_house_404(authenticated_client) -> None:
    status, page = await _page(await authenticated_client("eve", "admin"), "/bodies/zz-nobody")

    assert status == 404
    assert 'data-testid="error-message"' in page


async def test_a_record_that_cannot_be_read_says_why_and_not_where_it_asked(authenticated_client, monkeypatch) -> None:
    monkeypatch.setattr(config.get().board_records, "url", "http://127.0.0.1:1")
    client = await authenticated_client("eve", "admin")

    for path in ("/", "/bodies/arbustum"):
        status, page = await _page(client, path)
        assert status == 503, path
        assert "the board records feed" in page
        assert "127.0.0.1" not in page, "where the feed is asked is the log's"


async def test_a_search_offers_the_directory_s_accounts_by_uid_or_name(authenticated_client) -> None:
    client = await authenticated_client("eve", "admin")

    by_name = await (await client.get("/api/roster/accounts?search=kurt%20mc")).get_json()
    by_uid = await (await client.get("/api/roster/accounts?search=T")).get_json()

    assert by_name == {"data": [{"uid": "kurt", "publicName": "Kurt McCullough"}], "count": 1}
    assert [account["uid"] for account in by_uid["data"]] == ["bt", "kurt"], "by uid, whichever matched"
    assert "mail" not in by_uid["data"][0]


async def test_a_search_longer_than_anybody_types_is_refused(authenticated_client) -> None:
    response = await (await authenticated_client("eve", "admin")).get(f"/api/roster/accounts?search={'a' * 201}")

    assert response.status_code == 400


async def test_the_uids_a_page_holds_are_named_by_the_directory_or_the_files(authenticated_client) -> None:
    client = await authenticated_client("eve", "admin")
    await client.get("/api/roster/record")  # the record read, so the files' names are known

    named = await (await client.get("/api/roster/named?uid=bt&uid=nozer&uid=zz-nobody&uid=bt")).get_json()

    assert named == [{"uid": "bt", "name": "Brian T. Torphic"}, {"uid": "nozer", "name": "Noëlle Özer"}]


async def test_where_the_directory_cannot_be_asked_the_uids_are_named_as_the_files_name_them(
    authenticated_client, monkeypatch
) -> None:
    """As the page's own header names them (`bodies._names`): the two never name one person two ways."""
    client = await authenticated_client("eve", "admin")
    await client.get("/api/roster/record")
    monkeypatch.setattr(config.get().directory, "url", "http://127.0.0.1:1")

    response = await client.get("/api/roster/named?uid=bt")

    assert response.status_code == 200
    assert await response.get_json() == [{"uid": "bt", "name": "Brian Torphic"}]


async def test_more_uids_than_any_body_has_are_refused(authenticated_client) -> None:
    asked = "&".join(f"uid=u{n}" for n in range(501))

    response = await (await authenticated_client("eve", "admin")).get(f"/api/roster/named?{asked}")

    assert response.status_code == 400
