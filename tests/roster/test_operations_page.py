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
from app.roster import feed, files, operations, readback, reporter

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


@pytest.mark.parametrize(
    ("path", "method"),
    [("/admin/roster", "GET"), ("/admin/roster/reseed", "POST"), ("/admin/roster/look-again", "POST")],
)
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


async def test_an_import_the_files_cannot_carry_says_so_once(authenticated_client, last_check, monkeypatch) -> None:
    async def refused(_by: str | None) -> dict[str, Any]:
        raise RefusedError(
            409, "Nothing was imported: the file has to be put right in svn first. Two rows are one body."
        )

    monkeypatch.setattr(operations, "import_reporter", refused)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/import-reporter", "POST")

    assert status == 409
    assert "Nothing was imported: the file has to be put right in svn first. Two rows are one body." in page
    assert "not imported: Nothing" not in page


def _reporter_answers(monkeypatch) -> None:
    async def fetched() -> tuple[dict[str, Any], dict[str, Any]]:
        return {}, {}

    monkeypatch.setattr(reporter, "fetch", fetched)


def _seeding_raises(monkeypatch, raised: Exception) -> None:
    async def seeding() -> None:
        raise raised

    monkeypatch.setattr(feed, "ensure_seeded", seeding)


async def test_where_reporter_does_not_answer_the_page_says_it_is_reporter(
    authenticated_client, last_check, monkeypatch
) -> None:
    """Through the operation, as reporter fails: its client's error, which is no `UnavailableError` of its own."""
    monkeypatch.setattr(reporter, "COMMITTERS_URL", "http://127.0.0.1:1/projects.json")

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/import-reporter", "POST")

    assert status == 503
    assert "Reporter&#39;s history was not imported: reporter.apache.org does not answer. Try again later." in page
    assert "127.0.0.1" not in page, "where it was asked is the log's"


async def test_where_the_feed_does_not_answer_the_page_says_it_is_the_feed(
    authenticated_client, last_check, monkeypatch
) -> None:
    _reporter_answers(monkeypatch)
    _seeding_raises(monkeypatch, UnavailableError("board_records.url is not set"))

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/import-reporter", "POST")

    assert status == 503
    assert "the board records feed, which the roster first reads its record against, does not answer" in page
    assert "reporter.apache.org does not answer" not in page


async def test_a_feed_that_refuses_the_roster_is_not_said_to_refuse_the_admin(
    authenticated_client, last_check, monkeypatch
) -> None:
    """The feed refusing the roster's token is the deployment's error, 500, and not the 403 of an admin who may not -
    on the page and on the API's route alike."""
    _reporter_answers(monkeypatch)
    _seeding_raises(monkeypatch, RefusedError(403, "the board records refused the roster's token"))
    client = await _admin(authenticated_client)

    status, page = await _page(client, "/admin/roster/import-reporter", "POST")
    api = await client.post("/api/roster/import-reporter")

    assert status == 500
    assert "the board records feed refuses the roster" in page
    assert api.status_code == 500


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


async def test_before_the_roster_is_seeded_the_reporting_lines_page_says_the_import_reads_it_first(
    authenticated_client, monkeypatch
) -> None:
    async def preview() -> dict[str, Any]:
        return {**_LINES, "seeded": False, "rows": []}

    monkeypatch.setattr(operations, "reporting_lines", preview)

    _, page = await _page(await _admin(authenticated_client), "/admin/roster/reporting-lines")

    assert (
        "The roster has not been read from committee-info yet, so it holds no office. The import reads it first."
        in page
    )


async def test_where_the_board_records_refuse_the_roster_the_reporting_lines_page_says_so(
    authenticated_client, monkeypatch
) -> None:
    async def refused() -> dict[str, Any]:
        raise operations.FeedRefusedError("the board records refused the roster's token")

    monkeypatch.setattr(operations, "reporting_lines", refused)

    status, page = await _page(await _admin(authenticated_client), "/admin/roster/reporting-lines")

    assert status == 500
    assert 'data-testid="error-message"' not in page, "the page's own, not the house error page"
    assert "Nothing is shown: the board records feed refuses the roster" in page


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


@pytest.mark.parametrize(
    ("looked", "said"),
    [
        (readback.LookedAgain(looked=10, changed=3), "Looked again at 10 rows of the last year: 3 changed."),
        (readback.LookedAgain(looked=1, changed=0), "Looked again at 1 row of the last year: none changed."),
        (
            readback.LookedAgain(looked=4, changed=1, unmatched=2),
            "Looked again at 4 rows of the last year: 1 changed, and 2 could not be matched: the roster&#39;s log says why.",
        ),
    ],
    ids=["some changed", "none changed", "some not matched"],
)
async def test_looking_again_for_decisions_says_what_it_looked_at_and_changed(
    authenticated_client, last_check, monkeypatch, looked, said
) -> None:
    async def look_again() -> readback.LookedAgain:
        return looked

    monkeypatch.setattr(operations, "look_again", look_again)
    client = await _admin(authenticated_client)

    _, page = await _page(client)
    status, done = await _page(client, "/admin/roster/look-again", "POST")

    assert "Look again for decisions</button>" in page
    assert status == 200
    assert 'id="operation-done"' in done
    assert said in done


@pytest.mark.parametrize(
    ("failed", "status", "said"),
    [
        (
            UnavailableError("GET http://feed/: refused"),
            503,
            "the board records feed does not answer. Try again later.",
        ),
        (RefusedError(403, "not for this token"), 500, "the board records feed refuses the roster."),
        (RuntimeError("database is locked"), 500, "it failed, and the roster&#39;s log says why."),
    ],
    ids=["the feed does not answer", "the feed refuses the roster", "anything else"],
)
async def test_looking_again_where_it_could_not_says_why_as_the_other_operations_do(
    authenticated_client, last_check, monkeypatch, failed, status, said
) -> None:
    """In the page's words, never the error's: that is the log's to say."""

    async def look_again() -> readback.LookedAgain:
        return readback.LookedAgain(failed=failed)

    monkeypatch.setattr(operations, "look_again", look_again)

    answered, page = await _page(await _admin(authenticated_client), "/admin/roster/look-again", "POST")

    assert answered == status
    assert 'id="operation-failed"' in page
    assert f"Nothing was looked at again: {said}" in page
    assert str(failed) not in page
