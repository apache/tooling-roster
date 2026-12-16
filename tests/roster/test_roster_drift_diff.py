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

"""The round trip's diff, for BAT's server status page: a preview in the roster's status, and the whole of it on
asking.

The status (`GET /api/roster/status`) carries the first lines of each file's diff; `GET /api/roster/drift?file=`
answers all of it, as the last check computed it, for the dialog the page opens.
"""

from __future__ import annotations

import datetime
import difflib
from typing import Any

import pytest

from app import config
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import committee_info, files
from app.roster.working_copy import File
from tests.fakes import roles as held_roles
from tests.roster.test_roster_committee_info_carried import TXT, _read

_CHECKED = datetime.datetime(2026, 11, 11, 3, 15, tzinfo=datetime.UTC)


def _diff(lines: int) -> list[str]:
    """A unified diff `lines` long, each line its own, so that a cut anywhere shows."""
    before = [f"line {n} as the file has it" for n in range(lines)]
    after = [f"line {n} as the record has it" for n in range(lines)]
    return list(difflib.unified_diff(before, after, "working copy", "record", lineterm=""))


_RULE = "=" * 20


def committee_info_lines(sections: int) -> list[str]:
    """committee-info.txt's shape: a heading, two members, and blank lines and a rule that repeat
    through the whole file. 30 sections are 210 lines, past where autojunk sets in."""
    lines: list[str] = []
    for n in range(sections):
        lines += [f"* Committee {n}", "", f"    Ada {n} <ada{n}@example.org>", f"    Bea {n} <bea{n}@example.org>"]
        lines += ["", _RULE, ""]
    return lines


def readdressed(lines: list[str]) -> list[str]:
    return [line.replace("@example.org>", "@example.net>") for line in lines]


def changes(diff: list[str]) -> list[str]:
    return [line for line in diff if line[:1] in "+-" and not line.startswith(("--- ", "+++ "))]


def readdressing(sections: int) -> list[str]:
    """The changes `readdressed` makes to `committee_info_lines(sections)`, and nothing else."""
    return [
        line
        for n in range(sections)
        for line in (
            f"-    Ada {n} <ada{n}@example.org>",
            f"-    Bea {n} <bea{n}@example.org>",
            f"+    Ada {n} <ada{n}@example.net>",
            f"+    Bea {n} <bea{n}@example.net>",
        )
    ]


@pytest.fixture
async def admin(authenticated_client, board_records_fake, monkeypatch) -> Any:
    """An admin, signed in; and the board records feed answering, with nothing published, for the status."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    return await authenticated_client("halldor", roles="admin")


async def _drift(admin: Any) -> dict[str, Any]:
    """The round trip, as the roster's status says it for BAT's server status page."""
    response = await admin.get("/api/roster/status")
    assert response.status_code == 200, await response.get_data(as_text=True)
    return (await response.get_json())["drift"]


@pytest.fixture
def last_check(monkeypatch):
    def seed(drift: files.Drift | None) -> None:
        monkeypatch.setattr(files._STATUS, "last", drift)

    return seed


# --- what the round trip keeps ------------------------------------------------------------------


async def test_the_round_trip_keeps_the_whole_diff(running_app, monkeypatch) -> None:
    """A working copy that every other line has gone from: the record renders them back, and every
    one of them is in the diff the check keeps - not the first 40 lines of it."""
    read = files._working_copy

    def half(ds_type: File) -> str:
        text = read(ds_type)
        return "\n".join(text.splitlines()[::2]) if ds_type == File.CI_TXT else text

    monkeypatch.setattr(files, "_working_copy", half)
    async with running_app.app_context():
        drift = await files.round_trip()
        whole = read(File.CI_TXT)

    expected = list(
        difflib.unified_diff(
            "\n".join(whole.splitlines()[::2]).splitlines(), whole.splitlines(), "working copy", "record", lineterm=""
        )
    )
    assert len(expected) > 40, "the fixture is too short to tell a whole diff from a cut one"
    assert drift.differences["CI_TXT"] == expected


async def test_a_file_that_differs_only_in_its_line_endings_still_has_a_diff(running_app, monkeypatch) -> None:
    """`splitlines` reads CRLF and LF alike, so the unified diff of such a file is empty - and a file
    listed with no diff offered a full diff the endpoint answered 404 for."""
    read = files._working_copy

    def crlf(ds_type: File) -> str:
        text = read(ds_type)
        return text.replace("\n", "\r\n") if ds_type == File.CI_TXT else text

    monkeypatch.setattr(files, "_working_copy", crlf)
    async with running_app.app_context():
        drift = await files.round_trip()

    assert drift.differences["CI_TXT"] == [
        "--- working copy",
        "+++ record",
        "(the files differ only in line endings or the final newline)",
    ]


def test_a_line_repeated_through_a_long_file_is_not_reported_changed(monkeypatch) -> None:
    """committee-info.txt runs to thousands of lines, and its blank lines and rules repeat through all of
    it: a diff that would not match a line so common reported the ones beside a change removed and added."""
    monkeypatch.setattr(files, "_working_copy", lambda _ds_type: "\n".join(committee_info_lines(30)) + "\n")

    differences = files._differences({File.CI_TXT: "\n".join(readdressed(committee_info_lines(30))) + "\n"})

    assert changes(differences["CI_TXT"]) == readdressing(30)


# --- the endpoint -------------------------------------------------------------------------------


async def test_the_full_diff_is_served_whole(admin, last_check) -> None:
    diff = _diff(60)
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": diff}))

    response = await admin.get("/api/roster/drift?file=CI_TXT")

    assert response.status_code == 200
    answer = await response.get_json()
    assert answer == {"checked_at": _CHECKED.isoformat(), "lines": diff}
    assert "+line 59 as the record has it" in answer["lines"]


async def test_the_full_diff_is_not_kept_by_a_cache(admin, last_check) -> None:
    """committee-info is private: neither the browser nor anything between keeps a copy."""
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(3)}))

    response = await admin.get("/api/roster/drift?file=CI_TXT")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"


async def test_there_is_no_full_diff_before_the_first_check(admin, last_check) -> None:
    last_check(None)

    response = await admin.get("/api/roster/drift?file=CI_TXT")

    assert response.status_code == 200
    assert await response.get_json() == {"checked_at": None, "lines": []}


async def test_there_is_no_full_diff_of_a_file_that_came_back(admin, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(3)}))

    response = await admin.get("/api/roster/drift?file=CI_YAML")

    assert response.status_code == 200
    assert await response.get_json() == {"checked_at": _CHECKED.isoformat(), "lines": []}


@pytest.mark.parametrize("file", ["BOARD_DIR", "nothing"])
async def test_there_is_no_full_diff_of_a_file_the_round_trip_does_not_read(admin, last_check, file: str) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(3)}))

    response = await admin.get(f"/api/roster/drift?file={file}")

    assert response.status_code == 400
    assert f"{file} is not a file of the round trip, which reads CI_TXT and CI_YAML" in await response.get_data(
        as_text=True
    )


@pytest.mark.parametrize("roles", ["", "secretary"])
async def test_nobody_but_an_admin_may_read_the_full_diff(
    running_app, authenticated_client, last_check, monkeypatch, roles: str
) -> None:
    """The Secretary does not pass the admin's gate, nor does somebody with an account and no role."""
    held_roles.holding(monkeypatch, known=["dle"])
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(3)}))
    client = await authenticated_client("dle", roles=roles)

    response = await client.get("/api/roster/drift?file=CI_TXT")

    assert response.status_code == 403
    assert "line 0" not in await response.get_data(as_text=True)


# --- the status ---------------------------------------------------------------------------------


async def test_the_status_names_each_file_that_differs_and_no_other(admin, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(60)}))

    drift = await _drift(admin)

    assert list(drift["differences"]) == ["CI_TXT"]
    assert datetime.datetime.fromisoformat(drift["checked_at"]) == _CHECKED


async def test_the_status_names_no_file_where_nothing_differs(admin, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={}, gaps=["arbustum: a gap"]))

    drift = await _drift(admin)

    assert (drift["differences"], drift["gaps"]) == ({}, ["arbustum: a gap"])


async def test_the_status_keeps_its_preview_and_says_it_is_one(admin, last_check) -> None:
    diff = _diff(60)
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": diff}))

    drift = await _drift(admin)

    assert drift["differences"]["CI_TXT"] == {"preview": diff[:40], "total": len(diff)}


async def test_the_status_does_not_cut_a_whole_diff(admin, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(3)}))

    drift = await _drift(admin)

    assert drift["differences"]["CI_TXT"] == {"preview": _diff(3), "total": len(_diff(3))}


# --- is anybody missing -------------------------------------------------------------------------


async def test_a_member_the_record_lost_is_a_missing_person_and_still_a_gap() -> None:
    bodies, layout = await _read()
    bodies["carrack"].pmc = [m for m in bodies["carrack"].pmc if m.uid != "ked"]

    missing = committee_info.missing_people(bodies, layout)

    assert missing == ["carrack: ked is on the file's roster and not the record's"]
    assert set(missing) <= set(committee_info.gaps(bodies, layout))


async def test_a_heading_the_yaml_contradicts_is_a_gap_and_no_missing_person() -> None:
    bodies, layout = await _read()

    assert committee_info.gaps(bodies, layout) != []
    assert committee_info.missing_people(bodies, layout) == []


def _carrack_row(layout, uid: str):
    block = next(block for block in layout.blocks if block.id == "carrack")
    return next(row for row in block.rows if row.person.uid == uid)


async def test_a_chair_the_record_lost_is_a_missing_person() -> None:
    bodies, layout = await _read()
    row = next(row for rows in layout.tables.values() for row in rows if not bodies[row.id].kind.is_office)
    bodies[row.id].chair = None

    gap = f"{row.id}: the file names {row.person.email!r}, the record holds None"
    assert gap in committee_info.missing_people(bodies, layout)


async def test_an_officer_the_record_lost_is_a_missing_person() -> None:
    bodies, layout = await _read()
    row = next(row for rows in layout.tables.values() for row in rows if bodies[row.id].kind.is_office)
    bodies[row.id].holder = None

    gap = f"{row.id}: the file names {row.person.email!r}, the record holds None"
    assert gap in committee_info.missing_people(bodies, layout)


async def test_a_member_with_no_account_is_a_missing_person() -> None:
    bodies, layout = await _read()
    _carrack_row(layout, "raberg").person.uid = None

    assert committee_info.missing_people(bodies, layout) == ["carrack: a member with no account: 'raberg@apache.org'"]


async def test_a_join_date_that_is_not_a_date_is_a_gap_and_no_missing_person() -> None:
    bodies, layout = await _read()
    _carrack_row(layout, "raberg").added.expected = None

    assert "carrack: raberg joined '2026-10-14', which is not a date" in committee_info.gaps(bodies, layout)
    assert committee_info.missing_people(bodies, layout) == []


async def test_a_yaml_key_the_record_does_not_hold_is_a_gap_and_no_missing_person() -> None:
    parser = CommitteeInfoParser(TXT)
    ci_yaml = await parser.parse_yaml()
    ci_yaml.data[":tlps"]["gallet"][":logo"] = "gallet.svg"
    bodies, layout = committee_info.read(await parser.parse_txt(), ci_yaml)

    assert "gallet: yaml key :logo is not in the record" in committee_info.gaps(bodies, layout)
    assert committee_info.missing_people(bodies, layout) == []


async def test_the_status_says_a_chair_the_record_lost_is_missing(running_app, admin, monkeypatch) -> None:
    """Through the round trip, not a seeded `Drift`: what the status says is what the check classified."""
    read = committee_info.read

    def without_a_chair(*args, **kwargs):
        bodies, layout = read(*args, **kwargs)
        bodies["arbustum"].chair = None
        return bodies, layout

    monkeypatch.setattr(committee_info, "read", without_a_chair)
    async with running_app.app_context():
        drift = await files.round_trip()

    assert drift.missing_people == ["arbustum: the file names 'bt@example.org', the record holds None"]
    assert (await _drift(admin))["missing_people"] == drift.missing_people


async def test_the_status_says_nobody_is_missing_from_the_record(admin, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _diff(3)}, gaps=["gallet: a heading"]))

    drift = await _drift(admin)

    assert (drift["gaps"], drift["missing_people"]) == (["gallet: a heading"], [])


async def test_the_status_says_who_is_missing_from_the_record(admin, last_check) -> None:
    gap = "carrack: ked is on the file's roster and not the record's"
    last_check(files.Drift(checked_at=_CHECKED, differences={}, gaps=[gap], missing_people=[gap]))

    drift = await _drift(admin)

    assert drift["missing_people"] == [gap]
