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
"""The roster's operations page (`app.admin.roster_operations`, `/admin/roster`): when committee-info was last
round-tripped and the whole diff of each file that did not come back, reading the files again, reporter's history,
and the import of the reporting lines - each saying on the page what it did, or why it did nothing. What each operation
does is `app.roster.operations`', and the API's tests ask it (`test_roster_operations.py`); these ask the pages."""

from __future__ import annotations

import datetime
import urllib.parse
from typing import Any

import pytest
from asfauthz.quart.service_http import RefusedError, UnavailableError

from app import config
from app.roster import files, operations

_CHECKED = datetime.datetime(2026, 11, 11, 3, 15, tzinfo=datetime.UTC)
_DIFF = ["--- CI_TXT", "+++ rendered", "@@ -1 +1 @@", "-a line", "+another line"]


@pytest.fixture
def last_check(monkeypatch):
    """The round trip as last checked, for the page to show: `last_check(drift)`, or None for none since the start."""

    def checked(drift: files.Drift | None) -> None:
        monkeypatch.setattr(files._STATUS, "last", drift)

    checked(None)
    return checked


async def _admin(authenticated_client):
    return await authenticated_client("halldor", "admin")


async def _page(client, path: str = "/admin/roster", method: str = "GET") -> tuple[int, str]:
    response = await client.open(path, method=method)
    return response.status_code, await response.get_data(as_text=True)


@pytest.mark.parametrize(("path", "method"), [("/admin/roster", "GET"), ("/admin/roster/reseed", "POST")])
async def test_nobody_but_an_admin_opens_the_page_or_runs_an_operation(
    authenticated_client, monkeypatch, path, method
) -> None:
    ran: list[None] = []

    async def reseed() -> dict[str, Any]:
        ran.append(None)
        return {"round_trips": True}

    monkeypatch.setattr(operations, "reseed", reseed)
    secretary = await authenticated_client("dle", "secretary")

    status, _ = await _page(secretary, path, method)

    assert status == 403
    assert ran == []


async def test_the_sidebar_offers_an_admin_the_page(authenticated_client) -> None:
    _, page = await _page(await _admin(authenticated_client), "/admin/server-status")

    assert 'href="/admin/roster"' in page


async def test_before_the_first_round_trip_the_page_says_so(authenticated_client, last_check) -> None:
    status, page = await _page(await _admin(authenticated_client))

    assert status == 200
    assert "Not done since the roster started." in page
    assert "Show the full diff" not in page


async def test_files_that_come_back_are_said_to(authenticated_client, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={}))

    _, page = await _page(await _admin(authenticated_client))

    assert "As of Wed 11 Nov 2026, 03:15 UTC, both files come back byte for byte." in page


async def test_a_file_that_does_not_come_back_links_its_full_diff_of_that_check(
    authenticated_client, last_check
) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _DIFF}))

    _, page = await _page(await _admin(authenticated_client))

    row = page[page.index('data-file="CI_TXT"') :].split("</li>")[0]
    assert "5 lines differ." in row
    shown = urllib.parse.quote(_CHECKED.isoformat(), safe=":")
    assert f'href="/admin/roster-drift?file=CI_TXT&amp;checked_at={shown}"' in row
    assert 'data-file="CI_YAML"' not in page


async def test_the_full_diff_is_the_check_the_page_showed_and_no_other(authenticated_client, last_check) -> None:
    last_check(files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _DIFF}))
    client = await _admin(authenticated_client)
    shown = urllib.parse.quote(_CHECKED.isoformat())

    whole = await client.get(f"/admin/roster-drift?file=CI_TXT&checked_at={shown}")
    older = await client.get("/admin/roster-drift?file=CI_TXT&checked_at=2026-11-10T03:15:00%2B00:00")

    assert (whole.status_code, await whole.get_data(as_text=True)) == (200, "\n".join(_DIFF))
    assert whole.headers["Cache-Control"] == "no-store", "committee-info is private"
    assert older.status_code == 409
    assert "A newer check" in await older.get_data(as_text=True)


@pytest.mark.parametrize(
    ("drift", "file", "said"),
    [
        (None, "CI_TXT", "has not been round-tripped since the roster started"),
        (files.Drift(checked_at=_CHECKED, differences={"CI_TXT": _DIFF}), "CI_YAML", "does not differ"),
        (files.Drift(checked_at=_CHECKED, differences={}), "members.txt", "is not a file of the round trip"),
    ],
    ids=["no check", "a file that came back", "a file it does not read"],
)
async def test_there_is_no_full_diff_where_nothing_differs(authenticated_client, last_check, drift, file, said) -> None:
    last_check(drift)

    response = await (await _admin(authenticated_client)).get(f"/admin/roster-drift?file={file}")

    assert response.status_code == 404
    assert said in await response.get_data(as_text=True)


@pytest.mark.parametrize(
    ("round_trips", "said"),
    [(True, "Both come back byte for byte."), (False, "They do not come back byte for byte")],
)
async def test_reading_the_files_again_says_whether_they_come_back(
    authenticated_client, last_check, monkeypatch, round_trips, said
) -> None:
    async def reseed() -> dict[str, Any]:
        return {"round_trips": round_trips}

    monkeypatch.setattr(operations, "reseed", reseed)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/reseed", "POST")

    assert status == 200
    assert 'id="operation-done"' in page
    assert f"Read the files again. {said}" in page


async def test_of_record_the_files_are_not_read_again_by_hand(authenticated_client, last_check, monkeypatch) -> None:
    """No button, and the route refuses as the operation does, saying why on the page."""
    monkeypatch.setattr(config.get().roster, "reporting_section", False)
    monkeypatch.setattr(config.get().roster, "of_record", True)
    client = await _admin(authenticated_client)

    _, page = await _page(client)
    status, refused = await _page(client, "/admin/roster/reseed", "POST")

    assert "Read the files again</button>" not in page
    assert "The roster is of record" in page
    assert status == 409
    assert 'id="operation-failed"' in refused
    assert "The files were not read again: the roster is of record" in refused


async def test_the_import_of_reporter_s_history_says_what_it_did(authenticated_client, last_check, monkeypatch) -> None:
    by: list[str | None] = []

    async def imported(who: str | None) -> dict[str, Any]:
        by.append(who)
        return {"changes": 1, "pmc_members_not_in_the_file": 2, "unknown_committees": ["oldone"]}

    monkeypatch.setattr(operations, "import_reporter", imported)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/import-reporter", "POST")

    assert status == 200
    assert by == ["halldor"], "by the admin who ran it"
    assert "Imported reporter&#39;s history: 1 change." in page
    assert "PMC members reporter has and committee-info.txt does not: 2." in page
    assert "Committees the roster does not have: oldone." in page


@pytest.mark.parametrize(
    ("raised", "status", "said"),
    [
        (
            RefusedError(409, "Nothing was imported: the file has to be put right in svn first."),
            409,
            "put right in svn",
        ),
        (UnavailableError("reporter.apache.org at 127.0.0.1:1 did not answer"), 503, "does not answer. Try again"),
    ],
    ids=["refused", "unavailable"],
)
async def test_an_import_of_reporter_s_history_that_did_nothing_says_why(
    authenticated_client, last_check, monkeypatch, raised, status, said
) -> None:
    async def failing(_by: str | None) -> dict[str, Any]:
        raise raised

    monkeypatch.setattr(operations, "import_reporter", failing)

    answered, page = await _page(await _admin(authenticated_client), "/admin/roster/import-reporter", "POST")

    assert answered == status
    assert 'id="operation-failed"' in page
    assert said in page
    assert "127.0.0.1" not in page


_LINES: dict[str, Any] = {
    "seeded": True,
    "lines_set": 2,
    "rows": [
        {
            "office": "w3crelations",
            "name": "W3C Relations",
            "outcome": "set",
            "detail": "will report to the President",
            "decision": {
                "agenda_id": "2025-05-21",
                "title": "Set the line of W3C Relations",
                "reports_to": "president",
            },
        }
    ],
}


async def test_the_reporting_lines_page_shows_what_the_import_would_do_and_its_button(
    authenticated_client, monkeypatch
) -> None:
    async def preview() -> dict[str, Any]:
        return _LINES

    monkeypatch.setattr(operations, "reporting_lines", preview)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/reporting-lines")

    assert status == 200
    assert 'data-office="w3crelations" data-outcome="set"' in page
    assert 'action="/admin/roster/import-reporting-lines"' in page
    assert 'class="btn btn-primary">Import reporting lines</button>' in page


async def test_the_import_of_the_reporting_lines_says_what_it_did(authenticated_client, monkeypatch) -> None:
    async def run(_by: str | None) -> dict[str, Any]:
        return _LINES

    monkeypatch.setattr(operations, "import_reporting_lines", run)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/import-reporting-lines", "POST")

    assert status == 200
    assert "Imported: 2 lines set." in page
    assert "Import reporting lines</button>" not in page, "done: what it did, and no button to do it again"


async def test_where_the_board_records_cannot_be_asked_the_reporting_lines_page_says_so(
    authenticated_client, monkeypatch
) -> None:
    async def unasked() -> dict[str, Any]:
        raise UnavailableError("the board records cannot be asked now: no answer")

    monkeypatch.setattr(operations, "reporting_lines", unasked)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/reporting-lines")

    assert status == 503
    assert "Nothing is shown: the board records cannot be asked now" in page
    assert "Import reporting lines</button>" not in page
