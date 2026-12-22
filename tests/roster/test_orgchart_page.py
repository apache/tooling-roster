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
"""The org chart page, `/orgchart` (`app.client.orgchart`): the roster's chart as a tree under the board, and what
cannot be placed under it in a section of its own. The tree is BAT's, and so are its tests here; the page's are the
roster's."""

from __future__ import annotations

import html.parser
import random
import re
from typing import Any

import asfquart
import pytest
import quart

from app import config
from app.client import bodies
from app.client import orgchart as org_chart
from app.roster import feed, store
from app.roster.record import Kind
from tests.roster.test_roster_orgchart import FIXTURE_MEETING, _applied


def _entry(
    id_: str, kind: str, reports_to: str | None = "board", *, name: str | None = None, holder: str | None = None
) -> dict[str, Any]:
    return {
        "id": id_,
        "name": name or id_.title(),
        "kind": kind,
        "holder": holder,
        "reports_to": reports_to,
        "basis": "resolution" if reports_to else "unknown",
    }


BOARD = {"id": "board", "name": "Board of Directors", "kind": "board", "holder": None, "reports_to": None}


def _names(nodes: tuple[org_chart.Node, ...] | list[org_chart.Node]) -> list[str]:
    return [node.name for node in nodes]


def _find(chart: org_chart.Chart, id_: str) -> org_chart.Node:
    (node,) = [node for node in chart.nodes() if node.id == id_]
    return node


# --- the tree ---------------------------------------------------------------------------------------------------


def test_each_entry_is_under_the_entry_it_reports_to_with_the_board_at_the_top() -> None:
    chart = org_chart.build(
        [
            BOARD,
            _entry("president", "executive-office"),
            _entry("brand", "presidents-committee", "president"),
            _entry("treasurer", "executive-office"),
        ]
    )

    assert chart.board.id == "board"
    assert _names(chart.board.children) == ["President", "Treasurer"]
    assert _names(_find(chart, "president").children) == ["Brand"]
    assert chart.not_on_record == ()


def test_a_parent_lists_what_reports_to_it_by_kind_and_then_by_name() -> None:
    chart = org_chart.build(
        [
            BOARD,
            _entry("legal", "board-committee", name="Legal Affairs"),
            _entry("w3c", "additional-office", name="W3C Relations"),
            _entry("treasurer", "executive-office", name="Treasurer"),
            _entry("comdev", "board-committee", name="Community Development"),
            _entry("chair", "executive-office", name="Board Chair"),
        ]
    )

    assert _names(chart.board.children) == [
        "Board Chair",
        "Treasurer",
        "W3C Relations",
        "Community Development",
        "Legal Affairs",
    ]
    assert [(heading, _names(members)) for heading, members in chart.board.groups] == [
        ("Executive Officers", ["Board Chair", "Treasurer"]),
        ("Additional Officers", ["W3C Relations"]),
        ("Board Committees", ["Community Development", "Legal Affairs"]),
    ]


def test_the_board_is_the_root_even_where_the_chart_names_no_board() -> None:
    chart = org_chart.build([_entry("treasurer", "executive-office")])

    assert chart.board.name == "Board of Directors"
    assert _names(chart.board.children) == ["Treasurer"]
    assert chart.not_on_record == ()


# --- not on record ----------------------------------------------------------------------------------------------


def test_an_office_with_no_line_is_not_on_record_with_what_reports_to_it_under_it() -> None:
    chart = org_chart.build(
        [
            BOARD,
            _entry("w3crelations", "additional-office", None, name="W3C Relations"),
            _entry("assistant", "additional-office", "w3crelations", name="Assistant Vice President, W3C Relations"),
        ]
    )

    assert chart.board.children == ()
    (apart,) = chart.not_on_record
    assert apart.name == "W3C Relations"
    assert apart.reason == org_chart.NO_LINE
    assert _names(apart.children) == ["Assistant Vice President, W3C Relations"]
    assert apart.children[0].reason is None, "its own line is on record"


def test_a_line_to_a_body_that_has_ended_stops_there() -> None:
    chart = org_chart.build(
        [
            BOARD,
            _entry("orphan", "additional-office", "gone"),
            _entry("below", "additional-office", "orphan"),
        ]
    )

    (apart,) = chart.not_on_record
    assert (apart.id, apart.reason) == ("orphan", org_chart.ENDED)
    assert _names(apart.children) == ["Below"]


def test_a_president_s_committee_with_no_current_president_says_so() -> None:
    chart = org_chart.build([BOARD, _entry("brand", "presidents-committee", None)])

    (apart,) = chart.not_on_record
    assert (apart.id, apart.reason) == ("brand", org_chart.NO_PRESIDENT)


def test_a_line_that_leads_back_to_itself_is_not_on_record_and_each_body_is_listed_once() -> None:
    chart = org_chart.build(
        [
            BOARD,
            _entry("alpha", "additional-office", "beta"),
            _entry("beta", "additional-office", "alpha"),
            _entry("gamma", "additional-office", "beta"),
        ]
    )

    (apart,) = chart.not_on_record
    assert (apart.id, apart.reason) == ("alpha", org_chart.CIRCULAR)
    assert _names(apart.children) == ["Beta"]
    assert _names(apart.children[0].children) == ["Gamma"]
    assert sorted(node.id for node in chart.nodes()) == ["alpha", "beta", "board", "gamma"]


def test_a_body_whose_line_leads_into_a_loop_is_under_the_body_it_reports_to() -> None:
    """`aaa` is not on the loop `bbb` - `ccc`, and sorts before both: it is under `bbb`, not apart."""
    chart = org_chart.build(
        [
            BOARD,
            _entry("aaa", "additional-office", "bbb"),
            _entry("bbb", "additional-office", "ccc"),
            _entry("ccc", "additional-office", "bbb"),
        ]
    )

    (apart,) = chart.not_on_record
    assert (apart.id, apart.reason) == ("bbb", org_chart.CIRCULAR)
    assert _names(apart.children) == ["Aaa", "Ccc"]


def test_indenting_stops_at_three_levels_and_what_is_below_says_whom_it_reports_to() -> None:
    chart = org_chart.build(
        [
            BOARD,
            _entry("president", "executive-office"),
            _entry("brand", "presidents-committee", "president"),
            _entry("deep", "additional-office", "brand"),
            _entry("deeper", "additional-office", "deep"),
        ]
    )

    president = _find(chart, "president")
    assert _names(president.children) == ["Brand", "Deep", "Deeper"]
    assert [(node.via, node.children) for node in president.children] == [(None, ()), ("Brand", ()), ("Deep", ())]


_KINDS = ("executive-office", "additional-office", "board-committee", "presidents-committee")


def _on_a_loop(entry: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> bool:
    seen: set[str] = set()
    current = entry
    while current["reports_to"] in by_id and current["id"] not in seen:
        seen.add(current["id"])
        current = by_id[current["reports_to"]]
        if current["id"] == entry["id"]:
            return True
    return False


def _expected_reason(entry: dict[str, Any], by_id: dict[str, dict[str, Any]]) -> str:
    if entry["reports_to"] is None:
        return org_chart.NO_PRESIDENT if entry["kind"] == "presidents-committee" else org_chart.NO_LINE
    if entry["reports_to"] not in by_id:
        return org_chart.ENDED
    assert _on_a_loop(entry, by_id), f"{entry['id']} is apart, and neither its line nor a loop says why"
    return org_chart.CIRCULAR


def test_every_body_is_listed_once_under_its_line_or_apart_with_the_reason() -> None:
    """Random charts: each body once; under the body it reports to, or beside it saying so; or at the top of
    the not-on-record section with the reason its own line gives - circular only for a body on a loop."""
    rng = random.Random(46)  # noqa: S311 - a seeded sample of charts, not a secret
    for _ in range(3000):
        ids = [f"b{i}" for i in range(rng.randint(1, 9))]
        lines = [*ids, "board", None, "gone"]
        entries = [BOARD] + [_entry(id_, rng.choice(_KINDS), rng.choice(lines), name=id_.upper()) for id_ in ids]
        by_id = {entry["id"]: entry for entry in entries}
        chart = org_chart.build(entries)

        listed = [node for top in (chart.board, *chart.not_on_record) for node in _placed(top, None, by_id)]

        assert sorted(listed) == sorted(by_id), entries


def _placed(node: org_chart.Node, parent: org_chart.Node | None, by_id: dict[str, dict[str, Any]]) -> list[str]:
    """The ids under `node`, itself first, each checked against where its line says it belongs."""
    entry = by_id[node.id]
    if parent is None and node.id != "board":
        assert node.reason == _expected_reason(entry, by_id), by_id
    elif parent is not None and node.via is not None:
        assert (node.reason, node.via) == (None, by_id[entry["reports_to"]]["name"]), by_id
    elif parent is not None:
        assert (node.reason, parent.id) == (None, entry["reports_to"]), by_id
    return [node.id, *(id_ for child in node.children for id_ in _placed(child, node, by_id))]


# --- the page ---------------------------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _the_services_answer(app, board_records_fake, directory_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published; the directory names jorn as LDAP does, and nobody
    else, so the files name the rest."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    directory_fake.add("jorn", "Jessica Orn of LDAP")


@pytest.fixture(autouse=True)
def _no_names_kept(monkeypatch) -> None:
    """The names the page keeps (`org_chart.NAMES_FOR`), kept by no earlier test."""
    monkeypatch.setattr(org_chart, "_NAMES", {})


@pytest.fixture
async def seeded(running_app) -> Any:
    """The roster seeded from the fixture's committee-info, inside the running app."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        yield


async def _apply(running_app, *decisions: dict[str, Any]) -> None:
    async with running_app.app_context():
        await _applied(*decisions)


def _section(page: str, section_id: str) -> str:
    """The HTML of the `<section>` with this id."""
    found = re.search(rf'<section class="card" id="{section_id}".*?</section>', page, re.DOTALL)
    assert found is not None, f"no section {section_id}"
    return found.group(0)


class _Rows(html.parser.HTMLParser):
    """Each body's row on the page, and the body whose list it is in: `parent[id]`, None at the top."""

    def __init__(self, page: str) -> None:
        super().__init__()
        self.parent: dict[str, str | None] = {}
        self._open: list[str | None] = []
        self.feed(page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "li":
            body = dict(attrs).get("data-orgchart-body")
            if body is not None:
                self.parent[body] = next((above for above in reversed(self._open) if above), None)
            self._open.append(body)

    def handle_endtag(self, tag: str) -> None:
        if tag == "li":
            self._open.pop()


def _row(page: str, body: str) -> str:
    """The HTML of a body's own row, not what is listed under it."""
    found = re.search(rf'data-orgchart-body="{body}"><div class="bat-orgchart-node">(.*?)</div>', page, re.DOTALL)
    assert found is not None, f"no row for {body}"
    return found.group(1)


async def test_anybody_reads_the_chart_without_signing_in(seeded, running_app) -> None:
    response = await running_app.test_client().get("/orgchart")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=300"
    assert response.headers["Vary"] == "Cookie"
    page = await response.get_data(as_text=True)
    tree = _section(page, "orgchart")
    assert "Elected by the Members of the Foundation." in tree
    # the President linked to its page, and its holder inline by the roster's page of them, named as LDAP names her
    assert '<a href="/bodies/president">President</a>' in tree
    assert '<a href="/people/jorn">Jessica Orn of LDAP</a>' in _row(page, "president")
    assert "Chair" not in _row(page, "president"), "an office's holder is not its chair"
    # the PMCs, as many as the record holds current, where somebody who is not signed in can open them
    async with running_app.app_context():
        current = sum(1 for body in (await store.load()).bodies.values() if body.kind == Kind.PMC and body.current)
    assert current > 1
    assert f"{current} project management committees report to the board too." in tree
    assert 'href="https://projects.apache.org/committees.html"' in tree
    assert "The roster's home page</a> lists them." not in tree


async def test_a_holder_the_directory_has_no_name_for_is_named_as_the_files_name_them(seeded, running_app) -> None:
    page = await (await running_app.test_client().get("/orgchart")).get_data(as_text=True)

    assert re.search(r'<a href="/people/halldor">Heiðrós Halldórsson</a>', page)


async def test_no_row_links_out_to_a_board_history(seeded, running_app) -> None:
    """BAT's chart links each office to its board history on www.apache.org, which BAT core works out from the
    published minutes; the roster cannot, and links nothing in its place."""
    response = await running_app.test_client().get("/orgchart")

    page = await response.get_data(as_text=True)
    assert response.status_code == 200
    assert 'id="orgchart"' in page
    assert "Board history" not in page
    assert "bat-orgchart-history" not in page


async def test_a_signed_in_reader_s_page_is_kept_by_nobody_else_and_links_the_home_page(
    seeded, authenticated_client
) -> None:
    client = await authenticated_client("jorn")

    response = await client.get("/orgchart")

    assert response.headers["Cache-Control"] == "private, max-age=300"
    tree = _section(await response.get_data(as_text=True), "orgchart")
    assert '<a href="/">The roster\'s home page</a> lists them.' in tree
    assert "projects.apache.org" not in tree


async def test_each_body_is_in_the_list_of_the_body_it_reports_to(seeded, running_app) -> None:
    await _apply(running_app, *FIXTURE_MEETING)

    page = await (await running_app.test_client().get("/orgchart")).get_data(as_text=True)

    parent = _Rows(page).parent
    assert parent["board"] is None
    assert parent["president"] == "board"
    assert parent["brand"] == "president", "a President's committee, by its kind"
    assert parent["recordsstewardship"] == "board", "7D, at the direction of the board"
    assert parent["w3crelations"] == "board", "no line on record: under the board by default"
    assert parent["assistantvicepresidentw3crelations"] == "w3crelations", "7E, reporting to W3C Relations"
    assert "President&#39;s Committees" in _section(page, "orgchart")


async def test_an_office_with_no_line_on_record_is_drawn_under_the_board(seeded, running_app) -> None:
    """By default (`app.roster.orgchart`), and unmarked, as a line by kind is: the API says the basis."""
    page = await (await running_app.test_client().get("/orgchart")).get_data(as_text=True)

    assert _Rows(page).parent["w3crelations"] == "board"
    assert '<a href="/bodies/w3crelations">W3C Relations</a>' in _section(page, "orgchart")
    assert org_chart.NO_LINE not in page


async def test_before_the_record_is_read_the_page_says_so_with_a_503(running_app) -> None:
    async with running_app.app_context():
        assert not await store.is_seeded(), "the app has read the record already, so this covers nothing"

    response = await running_app.test_client().get("/orgchart")

    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Retry-After"] == "300"
    page = await response.get_data(as_text=True)
    assert "No org chart yet" in page
    assert 'id="orgchart"' not in page


async def test_a_signed_in_reader_the_home_page_lists_nothing_to_is_sent_to_projects(
    seeded, authenticated_client
) -> None:
    """A committer who is not an ASF member, chairs no PMC and is not root: the home page answers them 403, so the
    PMCs are linked where they can open them, as for somebody signed out."""
    client = await authenticated_client("jorn")
    async with client.session_transaction() as session:
        stored = dict(session[asfquart.APP.app_id])
        stored.update(isMember=False, isChair=False, isRoot=False)
        session[asfquart.APP.app_id] = stored

    response = await client.get("/orgchart")

    assert response.headers["Cache-Control"] == "private, max-age=300", "the sidebar names them all the same"
    tree = _section(await response.get_data(as_text=True), "orgchart")
    assert 'href="https://projects.apache.org/committees.html"' in tree
    assert "home page</a> lists them." not in tree


async def test_the_names_are_read_once_for_as_long_as_the_page_may_be_kept(seeded, running_app, monkeypatch) -> None:
    """The page is anybody's, and a reading of the names asks the directory for every account."""
    asked: list[None] = []
    named = bodies.people_named

    async def counted(record: Any) -> Any:
        asked.append(None)
        return await named(record)

    monkeypatch.setattr(bodies, "people_named", counted)
    client = running_app.test_client()

    first = await (await client.get("/orgchart")).get_data(as_text=True)
    second = await (await client.get("/orgchart")).get_data(as_text=True)

    assert len(asked) == 1
    assert "Jessica Orn of LDAP" in first and "Jessica Orn of LDAP" in second


async def test_the_page_says_what_each_row_cannot_show_otherwise(running_app) -> None:
    """Drawn from a chart the fixture does not make: a holder nobody names, by uid; a line below the depth the tree
    indents to, saying whom it reports to; and one PMC, in the singular."""
    entries = [
        BOARD,
        _entry("alpha", "executive-office", holder="ghost"),
        _entry("beta", "additional-office", "alpha"),
        _entry("gamma", "additional-office", "beta"),
        _entry("delta", "additional-office", "gamma"),
    ]
    chart = org_chart.build(entries)
    drawn = org_chart.Page(
        chart=chart, names={}, pages={node.id: f"/bodies/{node.id}" for node in chart.nodes()}, pmcs=1
    )

    async with running_app.test_request_context("/orgchart"):
        page = await quart.render_template("orgchart.html", drawn=drawn, listed_home=False)

    assert '<a href="/people/ghost">ghost</a>' in _row(page, "alpha")
    assert "Reports to Gamma." in _row(page, "delta")
    assert "1 project management committee reports to the board too." in page
