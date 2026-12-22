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

"""Hand edits checked as the roster reads them back (`app.roster.readback`): what is the board's alone
to decide is found, and looked for among its decisions - asked of the board records feed, on loopback - and what a
PMC or the members decide is not."""

from __future__ import annotations

import asyncio
import copy
import dataclasses
import datetime
from typing import TYPE_CHECKING, Any

import pytest

from app import config
from app.actions import board_record_client
from app.roster import feed, operations, readback, store, working_copy
from app.roster import service as roster_service
from app.roster.record import BOARD, VACANT, Body, Former, Kind, Membership
from app.roster.tables import RosterReadback
from tests.fakes import roles

if TYPE_CHECKING:
    from tests.fakes.board_records import BoardRecordsFake

TODAY = datetime.date(2025, 6, 20)


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published or decided until a test decides: for the first read
    that seeds the roster, and for the decisions a finding is checked against."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


@pytest.fixture
async def roster(running_app) -> Any:
    """The roster seeded from the fixture's committee-info, inside the running app."""
    async with running_app.app_context():
        async with store.LOCK:
            yield await feed.ensure_seeded()


def _read(roster: store.Roster) -> dict[str, Body]:
    return copy.deepcopy(roster.bodies)


def _decision(
    entity_id: str,
    *changes: dict[str, Any],
    decided_on: datetime.date = datetime.date(2025, 6, 18),
    outcome: str | None = "approved",
    title: str = "A resolution",
) -> dict[str, Any]:
    """A decision derived from the minutes, as the feed's fake records it (`BoardRecordsFake.decide`)."""
    return {
        "origin": "derived",
        "agenda_id": decided_on.isoformat(),
        "decided_on": decided_on.isoformat(),
        "outcome": outcome,
        "title": title,
        "entity_id": entity_id,
        "changes": list(changes),
    }


def _change(change_type: str, **payload: Any) -> dict[str, Any]:
    return {"change_type": change_type, **({"payload": payload} if payload else {})}


def _decided(fake: BoardRecordsFake, *decisions: dict[str, Any]) -> None:
    for decision in decisions:
        fake.decide(**decision)


def _chair_to_jorn(roster: store.Roster) -> list[readback.Finding]:
    read = _read(roster)
    read["arbustum"].chair = "jorn"
    return readback.findings(roster.bodies, read)


# --- what is found ------------------------------------------------------------------------------------


async def test_what_only_the_board_decides_is_found(roster) -> None:
    read = _read(roster)
    read["arbustum"].chair = "jorn"
    read["treasurer"].holder = "jorn"
    del read["boyau"]
    read["kununu"] = Body(id="kununu", kind=Kind.PMC, name="Kununu", chair="jorn")

    found = {(f.body_id, f.change, f.was, f.now) for f in readback.findings(roster.bodies, read)}

    assert found == {
        ("arbustum", "chair", "bt", "jorn"),
        ("treasurer", "holder", roster.bodies["treasurer"].holder, "jorn"),
        ("boyau", "ended", None, None),
        ("kununu", "established", None, None),
    }


async def test_what_a_pmc_the_members_the_president_or_a_resignation_decide_is_not_found(roster) -> None:
    read = _read(roster)
    read["arbustum"].pmc.append(Membership(uid="newbie", joined="2025-06-01"))
    read["arbustum"].chair = VACANT
    read["treasurer"].holder = VACANT
    presidents = next(b for b in read.values() if b.kind == Kind.PRESIDENTS_COMMITTEE and b.current)
    presidents.chair = "jorn"
    board = Body(id=BOARD, kind=Kind.BOARD, name="Board of Directors", pmc=[Membership(uid="jorn")])
    kept = {k: v for k, v in roster.bodies.items() if k != BOARD}
    read[BOARD] = board

    assert readback.findings(kept, read) == []


async def test_a_rename_by_hand_is_one_finding_and_not_an_end_and_an_establishment(roster) -> None:
    read = _read(roster)
    renamed = read.pop("boyau")
    renamed.id, renamed.name = "causeway", "Causeway"
    renamed.former.append(Former(id="boyau", name="Boyau"))
    read["causeway"] = renamed

    found = [(f.body_id, f.change, f.ids) for f in readback.findings(roster.bodies, read)]

    assert found == [("causeway", "renamed", ("causeway", "boyau"))]


async def test_a_body_ended_in_the_record_and_listed_again_by_hand_is_found(roster) -> None:
    """Seen in the files as read: carried over, the record's ended body would hide it."""
    ci_text, ci_yaml = await working_copy.get().load_ci()
    held = await store.load()
    held.bodies["boyau"].retired = "2025-01"

    await store.seed(ci_text, ci_yaml, None, kept=held)

    assert [(row.body_id, row.change) for row in await roster_service.get_roster_readbacks(10)] == [
        ("boyau", "established")
    ]


# --- the decision it is checked against ----------------------------------------------------------------


async def test_a_chair_is_matched_to_the_approved_decision_that_names_them(roster, board_records_fake) -> None:
    _decided(
        board_records_fake, _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn"))
    )

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert (row.decision_agenda, row.decision_says_who) == ("2025-06-18", True)


async def test_a_decision_naming_somebody_else_does_not_answer_for_the_change(roster, board_records_fake) -> None:
    """A PMC changes its chair every year or so: last year's rotation is not this one's authority."""
    _decided(
        board_records_fake, _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="kaz"))
    )

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert row.decision_id is None


async def test_a_decision_naming_nobody_is_found_and_said_to_name_nobody(roster, board_records_fake) -> None:
    _decided(board_records_fake, _decision("arbustum", _change("ChangeCommitteeChair")))

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert (row.decision_id is not None, row.decision_says_who) == (True, False)


@pytest.mark.parametrize(
    "decision",
    [
        _decision("arbustum", _change("ChangeCommitteeChair", chair="jorn"), outcome="not-approved"),
        _decision("arbustum", _change("ChangeCommitteeChair", chair="jorn"), outcome="tabled"),
        _decision(
            "arbustum", _change("ChangeCommitteeChair", chair="jorn"), decided_on=TODAY - datetime.timedelta(days=366)
        ),
        _decision("arbustum", _change("ChangeCommitteeChair", chair="jorn"), decided_on=datetime.date(2023, 1, 18)),
        _decision("arbustum", _change("RenameCommittee", project="arbustum")),
        _decision("carrack", _change("ChangeCommitteeChair", project="carrack", chair="jorn")),
    ],
    ids=[
        "not-approved",
        "tabled",
        "a-year-and-a-day-before",
        "more-than-a-year-before",
        "another-kind",
        "another-body",
    ],
)
async def test_a_decision_that_does_not_carry_the_change_is_not_found(roster, board_records_fake, decision) -> None:
    _decided(board_records_fake, decision)

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert row.decision_id is None


async def test_a_merge_answers_for_the_pmc_it_ended_though_it_is_filed_under_the_one_it_made(
    roster, board_records_fake
) -> None:
    _decided(
        board_records_fake,
        _decision(
            "kununu",
            _change("EstablishCommittee", project="kununu"),
            _change("TerminateCommittee", project="boyau"),
            title="Merge Apache Boyau into the Kununu Project",
        ),
    )
    read = _read(roster)
    del read["boyau"]

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.body_id, row.decision_title) == ("boyau", "Merge Apache Boyau into the Kununu Project")


# --- when it is kept ----------------------------------------------------------------------------------


async def test_a_read_back_through_the_seed_keeps_its_findings(roster) -> None:
    """The way the roster reads an edit made round it: the files again, with the record it held kept."""
    ci_text, ci_yaml = await working_copy.get().load_ci()
    held = await store.load()
    held.bodies["arbustum"].chair = "jorn"

    await store.seed(ci_text, ci_yaml, None, kept=held)

    assert [(row.body_id, row.change) for row in await roster_service.get_roster_readbacks(10)] == [
        ("arbustum", "chair")
    ]


async def test_a_read_that_is_not_saved_keeps_no_finding_to_be_found_again(roster, monkeypatch) -> None:
    ci_text, ci_yaml = await working_copy.get().load_ci()
    held = await store.load()
    held.bodies["arbustum"].chair = "jorn"

    async def refused(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store, "save", refused)
    with pytest.raises(RuntimeError):
        await store.seed(ci_text, ci_yaml, None, kept=held)

    assert await roster_service.get_roster_readbacks(10) == []


async def test_the_secretary_reads_what_was_read_back_and_nobody_else_does(
    roster, authenticated_client, monkeypatch
) -> None:
    """jorn, a director, has an account, and holds neither role the roster gives."""
    await roster_service.save_roster_readbacks(
        [RosterReadback(body_id="arbustum", body_name="Arbustum", change="chair", summary="chair bt to jorn")]
    )
    roles.holding(monkeypatch, known=["jorn"])
    secretary = await authenticated_client("dle", roles="secretary")
    director = await authenticated_client("jorn")

    rows = await (await secretary.get("/api/roster/readbacks")).get_json()

    assert [(r["bodyId"], r["summary"], r["decisionTitle"]) for r in rows] == [("arbustum", "chair bt to jorn", None)]
    assert (await director.get("/api/roster/readbacks")).status_code == 403


async def test_the_secretary_and_an_admin_have_the_page_and_its_link_and_nobody_else_does(
    roster, authenticated_client, monkeypatch
) -> None:
    """The page is the island's frame: the rows are the route's to answer, as above. jorn holds neither role."""
    roles.holding(monkeypatch, known=["jorn"])
    secretary = await authenticated_client("dle", roles="secretary")
    admin = await authenticated_client("eve", roles="admin")
    director = await authenticated_client("jorn")

    for reader in (secretary, admin):
        page = await reader.get("/readbacks")
        text = await page.get_data(as_text=True)
        assert page.status_code == 200
        assert 'id="readbacks-page"' in text
        assert 'href="/readbacks"' in text, "the sidebar offers it"
    refused = await director.get("/readbacks")
    assert refused.status_code == 403
    assert "read what the roster read back from committee-info" in await refused.get_data(as_text=True)
    assert 'href="/readbacks"' not in await (await director.get("/orgchart")).get_data(as_text=True)


# --- the review of #1025 --------------------------------------------------------------------------------


async def test_a_decision_a_year_ago_to_the_day_is_still_found(roster, board_records_fake) -> None:
    _decided(
        board_records_fake,
        _decision(
            "arbustum",
            _change("ChangeCommitteeChair", project="arbustum", chair="jorn"),
            decided_on=TODAY - readback.WITHIN,
        ),
    )

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert row.decision_id is not None


async def test_the_newest_decision_that_carries_the_change_is_the_one_found(roster, board_records_fake) -> None:
    older = datetime.date(2025, 1, 15)
    _decided(
        board_records_fake,
        _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn"), decided_on=older),
        _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn")),
    )

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert row.decision_agenda == "2025-06-18"


async def test_a_board_committee_ended_by_a_change_to_it_is_answered_by_that_change(roster, board_records_fake) -> None:
    read = _read(roster)
    committee = next(b for b in read.values() if b.kind == Kind.BOARD_COMMITTEE and b.current)
    del read[committee.id]
    _decided(board_records_fake, _decision(committee.id, _change("ChangeBoardCommittee", project=committee.id)))

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id is not None) == ("ended", True)


async def _office_to_jorn(roster: store.Roster) -> list[readback.Finding]:
    read = _read(roster)
    read["treasurer"].holder = "jorn"
    return readback.findings(roster.bodies, read)


def _appointed(
    fake: BoardRecordsFake, office: str, uid: str, decided_on: datetime.date = datetime.date(2025, 6, 18)
) -> None:
    fake.decide(**_decision(office, _change("ChangeOfficer"), decided_on=decided_on, title=f"Appoint {uid}"))
    fake.appoint(agenda_id=decided_on.isoformat(), office_id=office, person_uid=uid, verb="appointed")


async def test_an_officer_is_matched_by_who_the_meeting_appointed(roster, board_records_fake) -> None:
    """A `ChangeOfficer` has no action to name anybody in; the meeting's appointments do."""
    _appointed(board_records_fake, "treasurer", "jorn")

    [row] = await readback.check(await _office_to_jorn(roster), today=TODAY)

    assert (row.decision_id is not None, row.decision_says_who) == (True, True)


async def test_an_officer_appointed_last_year_does_not_answer_for_somebody_else_made_treasurer(
    roster, board_records_fake
) -> None:
    _appointed(board_records_fake, "treasurer", "mallory", decided_on=datetime.date(2024, 9, 18))

    [row] = await readback.check(await _office_to_jorn(roster), today=TODAY)

    assert row.decision_id is None


async def test_a_body_renamed_by_hand_under_its_own_id_is_found(roster) -> None:
    read = _read(roster)
    read["arbustum"].name = "Shrubbery"

    found = [(f.body_id, f.change) for f in readback.findings(roster.bodies, read)]

    assert found == [("arbustum", "renamed")]


async def test_a_pmc_moved_to_another_table_has_ended_as_one_and_begun_as_the_other(roster) -> None:
    read = _read(roster)
    read["carrack"].kind = Kind.ADDITIONAL_OFFICE
    read["carrack"].holder, read["carrack"].chair = "zulalila", None

    found = [(f.body_id, f.change) for f in readback.findings(roster.bodies, read)]

    assert found == [("carrack", "ended"), ("carrack", "established")]


async def test_a_merge_filed_under_a_pmc_does_not_answer_for_that_pmc_ending(roster, board_records_fake) -> None:
    """Filed under Arbustum, the PMC it makes, its ending is Boyau's: it is no authority for ending Arbustum."""
    _decided(
        board_records_fake,
        _decision(
            "arbustum",
            _change("EstablishCommittee", project="arbustum"),
            _change("TerminateCommittee", project="boyau"),
            title="Merge Apache Boyau into Arbustum",
        ),
    )
    read = _read(roster)
    del read["arbustum"]

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.body_id, row.decision_id) == ("arbustum", None)


async def test_a_presidents_committee_set_up_or_ended_by_hand_is_the_presidents(roster) -> None:
    read = _read(roster)
    ended = next(b for b in read.values() if b.kind == Kind.PRESIDENTS_COMMITTEE and b.current)
    del read[ended.id]
    read["outreach"] = Body(id="outreach", kind=Kind.PRESIDENTS_COMMITTEE, name="Outreach", chair="jorn")

    assert readback.findings(roster.bodies, read) == []


async def test_the_directors_listed_by_hand_are_the_members_and_not_found(roster) -> None:
    """A directors table the record did not hold, and one it no longer finds: neither is the board's."""
    read = _read(roster)
    kept = {k: v for k, v in roster.bodies.items() if k != BOARD}
    read[BOARD] = Body(id=BOARD, kind=Kind.BOARD, name="Board of Directors", pmc=[Membership(uid="jorn")])

    assert readback.findings(kept, read) == []
    assert readback.findings(read, kept) == []


async def test_a_finding_whose_decisions_cannot_be_read_is_kept_unchecked_rather_than_lost(roster, monkeypatch) -> None:
    async def unreadable(_since: datetime.date) -> list:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(board_record_client, "decisions_since", unreadable)

    [row] = await readback.check(_chair_to_jorn(roster), today=TODAY)

    assert (row.body_id, row.checked, row.decision_id) == ("arbustum", False, None)
    assert [(r.body_id, r.checked) for r in await roster_service.get_roster_readbacks(10)] == [("arbustum", False)]


async def test_a_merge_whose_actions_say_nobody_still_does_not_answer_for_ending_the_pmc_it_is_filed_under(
    roster,
    board_records_fake,
) -> None:
    """Withheld or never carried, a decision's changes have no payload: the merge's endings are still the
    other PMCs', and only its first change - founding Arbustum - is Arbustum's."""
    _decided(
        board_records_fake,
        _decision(
            "arbustum",
            _change("EstablishCommittee"),
            _change("TerminateCommittee"),
            _change("TerminateCommittee"),
            title="Merge Apache Boyau and Apache Carrack into Arbustum",
        ),
    )
    read = _read(roster)
    del read["arbustum"]

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.body_id, row.decision_id) == ("arbustum", None)


# --- the kind of body, an officer's committee, a decision recorded later, an id changed (#59) ----------------


NOW = datetime.datetime.now(datetime.UTC).date()
"""The day a row kept is stamped with, which `check_again` reads the year before of: the tests of it use it."""
RECENTLY = NOW - datetime.timedelta(days=2)


def _board_committee(read: dict[str, Body]) -> Body:
    return next(b for b in read.values() if b.kind == Kind.BOARD_COMMITTEE and b.current)


def _office_for_a_pmc(body_id: str, decided_on: datetime.date = datetime.date(2025, 6, 18)) -> dict[str, Any]:
    """A decision that ends a PMC and establishes an office in its place, as Community Development's did."""
    return _decision(
        body_id,
        _change("EstablishOffice", project=body_id),
        _change("TerminateCommittee", project=body_id),
        title="Establish an office and terminate the PMC",
        decided_on=decided_on,
    )


async def test_a_pmc_listed_as_a_board_committee_is_answered_for_its_end_alone(roster, board_records_fake) -> None:
    """The decision ends the PMC and establishes an office: nothing of it is about a board committee."""
    read = _read(roster)
    read["carrack"].kind = Kind.BOARD_COMMITTEE
    _decided(board_records_fake, _office_for_a_pmc("carrack"))

    rows = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert [(r.change, r.body_kind, r.decision_id is not None) for r in rows] == [
        ("ended", "pmc", True),
        ("established", "board-committee", False),
    ]


async def test_a_board_committee_listed_as_an_office_is_answered_for_its_dissolution_alone(
    roster, board_records_fake
) -> None:
    """As the Security Team's and Legal Affairs' were: the dissolution is the committee's, and establishes no office."""
    read = _read(roster)
    committee = _board_committee(read)
    committee.kind = Kind.ADDITIONAL_OFFICE
    _decided(board_records_fake, _decision(committee.id, _change("ChangeBoardCommittee", project=committee.id)))

    rows = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert [(r.change, r.decision_id is not None) for r in rows] == [("ended", True), ("established", False)]


@pytest.mark.parametrize(
    ("title", "found"),
    [
        ("Dissolve Legal Affairs as a Board Committee", True),
        ("Dissolve the Apache Security Team as a Committee of the Board", True),
        ("Terminate the Legal Affairs Committee", True),
        ("Terminate the Apache Legal Affairs Project Management Committee", False),
        ("Establish the Office of Vice President, Legal Affairs and Terminate the Apache Legal Affairs PMC", False),
    ],
    ids=["as a board committee", "as a committee of the board", "as BAT's form titles it", "a PMC's end", "a PMC"],
)
async def test_a_board_committee_dissolved_is_answered_by_a_decision_whose_title_names_no_project(
    roster, board_records_fake, title: str, found: bool
) -> None:
    """As BAT records a dissolution derived from the minutes: a `TerminateCommittee` with no payload, read from the
    title alone, as a PMC's end is. A PMC's end names the project or the PMC: the title tells the two apart."""
    read = _read(roster)
    committee = _board_committee(read)
    committee.kind = Kind.ADDITIONAL_OFFICE
    _decided(board_records_fake, _decision(committee.id, _change("TerminateCommittee"), title=title))

    rows = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert [(r.change, r.decision_id is not None) for r in rows] == [("ended", found), ("established", False)]


async def test_a_board_committee_established_is_answered_by_a_decision_whose_title_says_so(
    roster, board_records_fake
) -> None:
    read = _read(roster)
    read["kununu"] = Body(id="kununu", kind=Kind.BOARD_COMMITTEE, name="Kununu", chair="jorn")
    _decided(
        board_records_fake,
        _decision("kununu", _change("EstablishCommittee"), title="Establish the Kununu Committee as a Board Committee"),
    )

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id is not None) == ("established", True)


async def test_an_office_that_ended_is_not_answered_by_a_board_committee_s_dissolution(
    roster, board_records_fake
) -> None:
    read = _read(roster)
    del read["treasurer"]
    _decided(
        board_records_fake,
        _decision("treasurer", _change("TerminateCommittee"), title="Dissolve it as a Board Committee"),
    )

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id) == ("ended", None)


async def test_a_board_committee_established_is_not_answered_by_a_dissolution(roster, board_records_fake) -> None:
    read = _read(roster)
    read["kununu"] = Body(id="kununu", kind=Kind.BOARD_COMMITTEE, name="Kununu", chair="jorn")
    _decided(
        board_records_fake,
        _decision("kununu", _change("TerminateCommittee"), title="Dissolve the Kununu Committee as a Board Committee"),
    )

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id) == ("established", None)


async def test_a_board_committee_s_dissolution_filed_under_another_body_does_not_answer_for_it(
    roster, board_records_fake
) -> None:
    """With no payload, the body a derived decision is filed under is all that says whose it is."""
    read = _read(roster)
    committee = _board_committee(read)
    del read[committee.id]
    _decided(
        board_records_fake,
        _decision("arbustum", _change("TerminateCommittee"), title="Dissolve it as a Board Committee"),
    )

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id) == ("ended", None)


async def test_a_board_committee_s_chair_is_not_answered_by_its_establishment(roster, board_records_fake) -> None:
    read = _read(roster)
    committee = _board_committee(read)
    committee.chair = "jorn"
    _decided(
        board_records_fake,
        _decision(committee.id, _change("EstablishCommittee"), title="Establish the Committee as a Board Committee"),
    )

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id) == ("chair", None)


async def test_a_board_committee_that_ended_is_not_answered_for_by_a_pmc_ending(roster, board_records_fake) -> None:
    read = _read(roster)
    committee = _board_committee(read)
    committee.kind = Kind.ADDITIONAL_OFFICE
    _decided(board_records_fake, _office_for_a_pmc(committee.id))

    rows = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert [(r.change, r.decision_id is not None) for r in rows] == [("ended", False), ("established", True)]


async def test_a_board_committee_led_by_an_officer_is_answered_by_the_officer_s_appointment(
    roster, board_records_fake
) -> None:
    """As Legal Affairs' was: its chair is its Vice President, whom the board appoints as an officer."""
    read = _read(roster)
    committee = _board_committee(read)
    committee.chair = "jorn"
    _appointed(board_records_fake, committee.id, "jorn")

    [row] = await readback.check(readback.findings(roster.bodies, read), today=TODAY)

    assert (row.change, row.decision_id is not None, row.decision_says_who) == ("chair", True, True)


async def test_an_id_changed_with_the_name_kept_is_no_change_the_board_decides(roster) -> None:
    """As the OSPO's was, when its alias came in: not an end and an establishment."""
    read = _read(roster)
    body = read.pop("arbustum")
    body.id = "arb"
    read["arb"] = body

    assert readback.findings(roster.bodies, read) == []


async def test_an_id_changed_with_the_name_kept_still_says_what_else_changed(roster) -> None:
    read = _read(roster)
    body = read.pop("arbustum")
    body.id, body.chair = "arb", "jorn"
    read["arb"] = body

    found = [(f.body_id, f.change, f.now) for f in readback.findings(roster.bodies, read)]

    assert found == [("arb", "chair", "jorn")]


async def test_a_kind_is_named_as_a_reader_says_it(roster) -> None:
    read = _read(roster)
    read["carrack"].kind = Kind.ADDITIONAL_OFFICE

    summaries = [f.summary for f in readback.findings(roster.bodies, read)]

    assert summaries == ["Carrack no longer listed as a PMC", "Carrack listed as an additional office"]


async def test_a_decision_recorded_after_the_edit_is_found_when_the_rows_are_checked_again(
    roster, board_records_fake
) -> None:
    [row] = await readback.check(_chair_to_jorn(roster), today=NOW)
    assert row.decision_id is None
    _decided(
        board_records_fake,
        _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn"), decided_on=RECENTLY),
    )

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 1

    [kept] = await roster_service.get_roster_readbacks(10)
    assert (kept.id, kept.at, kept.decision_title, kept.checked) == (row.id, row.at, "A resolution", True)


async def test_a_row_still_without_a_decision_is_left_as_it_was(roster) -> None:
    await readback.check(_chair_to_jorn(roster), today=NOW)

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 0
    [kept] = await roster_service.get_roster_readbacks(10)
    assert (kept.decision_id, kept.checked) == (None, True)


async def test_a_row_not_checked_is_checked_once_the_decisions_can_be_read(roster, monkeypatch) -> None:
    async def unreadable(_since: datetime.date) -> list[Any]:
        raise board_record_client.UnavailableError("the feed is down")

    with monkeypatch.context() as down:
        down.setattr(board_record_client, "decisions_since", unreadable)
        [row] = await readback.check(_chair_to_jorn(roster), today=NOW)
    assert row.checked is False

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 1
    [kept] = await roster_service.get_roster_readbacks(10)
    assert (kept.decision_id, kept.checked) == (None, True)


async def test_a_row_older_than_a_year_is_not_checked_again(roster, board_records_fake) -> None:
    [row] = await readback.check(_chair_to_jorn(roster), today=NOW)
    _decided(
        board_records_fake,
        _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn"), decided_on=RECENTLY),
    )

    later = row.at.date() + readback.WITHIN + datetime.timedelta(days=1)

    assert (await readback.check_again(roster.bodies, today=later)).changed == 0


async def test_a_decision_that_does_not_carry_the_row_is_taken_off_it(roster, board_records_fake) -> None:
    """A row an older matcher kept with the wrong decision, as Community Development's were, is put right."""
    read = _read(roster)
    read["carrack"].kind = Kind.BOARD_COMMITTEE
    [_, established] = readback.findings(roster.bodies, read)
    _decided(board_records_fake, _office_for_a_pmc("carrack", RECENTLY))
    [wrong] = board_records_fake.decisions
    kept = readback._row(established, None)
    kept.decision_id, kept.decision_title = wrong["id"], wrong["title"]
    await roster_service.save_roster_readbacks([kept])

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 1

    [row] = await roster_service.get_roster_readbacks(10)
    assert (row.decision_id, row.decision_title) == (None, None)


async def test_a_row_keeps_a_decision_from_the_year_before_it_was_read(roster, board_records_fake) -> None:
    """Matched against the year before its reading, as `check` matched it, not the year before today."""
    decided = NOW - datetime.timedelta(days=300)
    _decided(
        board_records_fake,
        _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn"), decided_on=decided),
    )
    [row] = await readback.check(_chair_to_jorn(roster), today=NOW)
    assert row.decision_id is not None

    later = row.at.date() + datetime.timedelta(days=200)

    assert (await readback.check_again(roster.bodies, today=later)).changed == 0


async def test_a_row_kept_before_the_kind_was_is_matched_as_before(roster, board_records_fake) -> None:
    read = _read(roster)
    read["carrack"].kind = Kind.BOARD_COMMITTEE
    [_, established] = readback.findings(roster.bodies, read)
    await roster_service.save_roster_readbacks([readback._row(dataclasses.replace(established, kind=None), None)])
    _decided(board_records_fake, _office_for_a_pmc("carrack", RECENTLY))

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 1


def _chair_decision(decided_on: datetime.date, **payload: Any) -> dict[str, Any]:
    return _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", **payload), decided_on=decided_on)


async def test_a_decision_taken_after_the_edit_does_not_answer_for_it(roster, board_records_fake) -> None:
    """The board changing the chair again, in a resolution whose action names nobody, is not this edit's authority."""
    _decided(board_records_fake, _chair_decision(RECENTLY, chair="jorn"))
    [row] = await readback.check(_chair_to_jorn(roster), today=NOW)
    assert (row.decision_id is not None, row.decision_says_who) == (True, True)
    _decided(board_records_fake, _chair_decision(NOW + datetime.timedelta(days=30)))

    assert (await readback.check_again(roster.bodies, today=NOW + datetime.timedelta(days=31))).changed == 0


async def test_a_decision_more_than_a_year_before_the_edit_does_not_answer_for_it(roster, board_records_fake) -> None:
    """Though an older row has the catch-up read the decisions of the year before it."""
    older = readback._row(readback.findings(roster.bodies, {**_read(roster), "kununu": _kununu()})[0], None)
    older.at = datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=300)
    await roster_service.save_roster_readbacks([older])
    _decided(board_records_fake, _chair_decision(NOW - datetime.timedelta(days=400), chair="jorn"))
    await readback.check(_chair_to_jorn(roster), today=NOW)

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 0


def _kununu() -> Body:
    return Body(id="kununu", kind=Kind.PMC, name="Kununu", chair="jorn")


async def test_a_row_of_a_kind_no_longer_known_does_not_stop_the_others(roster, board_records_fake) -> None:
    await readback.check(_chair_to_jorn(roster), today=NOW)
    stranger = readback._row(readback.findings(roster.bodies, {**_read(roster), "kununu": _kununu()})[0], None)
    stranger.body_kind = "starship"
    await roster_service.save_roster_readbacks([stranger])
    _decided(board_records_fake, _chair_decision(RECENTLY, chair="jorn"))

    assert (await readback.check_again(roster.bodies, today=NOW)).changed == 1


async def test_a_body_found_by_its_name_is_answered_for_under_the_id_it_had(roster, board_records_fake) -> None:
    """A decision filed under the id the record knew, before the id changed by hand, is still its own."""
    read = _read(roster)
    body = read.pop("arbustum")
    body.id, body.chair = "arb", "jorn"
    read["arb"] = body
    _decided(board_records_fake, _chair_decision(RECENTLY, chair="jorn"))

    [row] = await readback.check(readback.findings(roster.bodies, read), today=NOW)

    assert (row.body_id, row.decision_id is not None) == ("arb", True)
    assert (await readback.check_again({"arb": body}, today=NOW)).changed == 0, "and keeps it when looked at again"


@pytest.mark.parametrize(
    "case", ["two current bodies of that name", "the body of that name still listed", "the body of that name ended"]
)
async def test_a_body_is_found_by_its_name_only_where_one_current_body_has_it_and_is_no_longer_listed(
    roster, case: str
) -> None:
    def under(body: Body, body_id: str) -> Body:
        copied = copy.deepcopy(body)
        copied.id = body_id
        return copied

    kept = copy.deepcopy(roster.bodies)
    read = _read(roster)
    read["arb"] = under(read["arbustum"], "arb")
    if case == "two current bodies of that name":
        kept["twin"] = under(kept["arbustum"], "twin")
        del read["arbustum"]
    elif case == "the body of that name ended":
        kept["arbustum"].retired = "2025-05"
        del read["arbustum"]

    found = {(f.body_id, f.change, f.summary) for f in readback.findings(kept, read)}

    # a new body: not the one of that name that is listed again
    assert ("arb", "established", "Arbustum listed") in found


async def test_a_catch_up_checks_the_rows_again(roster, board_records_fake) -> None:
    """The catch-up looks back from today, as it runs."""
    await readback.check(_chair_to_jorn(roster), today=NOW)
    _decided(
        board_records_fake,
        _decision("arbustum", _change("ChangeCommitteeChair", project="arbustum", chair="jorn"), decided_on=RECENTLY),
    )

    store.LOCK.release()
    try:
        await feed.catch_up()
    finally:
        await store.LOCK.acquire()

    [kept] = await roster_service.get_roster_readbacks(10)
    assert kept.decision_title == "A resolution"


async def test_an_admin_looks_again_by_hand_and_each_run_is_logged(roster, board_records_fake, caplog) -> None:
    """As the catch-up does at its end, under the lock it holds: the log says each run, whatever it changed."""
    await readback.check(_chair_to_jorn(roster), today=NOW)
    _decided(board_records_fake, _chair_decision(RECENTLY, chair="jorn"))

    store.LOCK.release()
    try:
        with caplog.at_level("INFO", logger="app.roster.readback"):
            first = await operations.look_again()
            second = await operations.look_again()
    finally:
        await store.LOCK.acquire()

    assert (first, second) == (readback.LookedAgain(1, 1), readback.LookedAgain(1, 0))
    assert caplog.text.count("looked again at 1 of the last year's readbacks: ") == 2


async def test_an_admin_looking_again_waits_for_the_catch_up_that_holds_the_lock(roster) -> None:
    """The look-again writes whole rows it read before matching them: beside a catch-up or a read-back, it would put
    back what they had just written."""
    await readback.check(_chair_to_jorn(roster), today=NOW)

    # the `roster` fixture holds the lock, as a catch-up would: unheld, the look-again ends well within the second
    looking = asyncio.ensure_future(operations.look_again())
    done, _ = await asyncio.wait({looking}, timeout=1.0)
    assert not done

    store.LOCK.release()
    try:
        assert (await looking).looked == 1
    finally:
        await store.LOCK.acquire()


async def test_looking_again_where_the_decisions_cannot_be_read_changes_nothing_and_says_why(
    roster, monkeypatch
) -> None:
    await readback.check(_chair_to_jorn(roster), today=NOW)

    async def unreadable(_since: datetime.date) -> list[Any]:
        raise board_record_client.UnavailableError("the feed is down")

    monkeypatch.setattr(board_record_client, "decisions_since", unreadable)

    looked = await readback.check_again(roster.bodies, today=NOW)

    assert (looked.changed, type(looked.failed)) == (0, board_record_client.UnavailableError)
    [kept] = await roster_service.get_roster_readbacks(10)
    assert (kept.decision_id, kept.checked) == (None, True), "as check left it"


async def test_a_row_that_cannot_be_matched_is_counted_and_the_others_are_matched(
    roster, board_records_fake, monkeypatch
) -> None:
    await readback.check(_chair_to_jorn(roster), today=NOW)
    stranger = readback._row(readback.findings(roster.bodies, {**_read(roster), "kununu": _kununu()})[0], None)
    await roster_service.save_roster_readbacks([stranger])
    _decided(board_records_fake, _chair_decision(RECENTLY, chair="jorn"))
    matched = readback._again

    def again(row: RosterReadback, *args: Any) -> RosterReadback | None:
        if row.body_id == "kununu":
            raise ValueError("a row no matcher can read")
        return matched(row, *args)

    monkeypatch.setattr(readback, "_again", again)

    looked = await readback.check_again(roster.bodies, today=NOW)

    assert (looked.looked, looked.changed, looked.unmatched) == (2, 1, 1)
