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

"""`/admin/server-log`: the log and its rotated files, the newest first, filtered by level and text before it is cut
into pages (`app.admin.server_log`)."""

from __future__ import annotations

import pathlib

import pytest

from app import config
from app.admin import server_log


def _line(n: int, level: str = "INFO", message: str | None = None) -> str:
    return f"[2026-12-22 10:00:{n:02d}.000] [1] [{level}] {message or f'entry {n}'}\n"


def _write(path: pathlib.Path, *lines: str) -> None:
    path.write_text("".join(lines), encoding="utf-8")


@pytest.fixture
def log(tmp_path: pathlib.Path) -> pathlib.Path:
    """`roster.log` holding entries 4 and 5, `roster.log.1` entries 2 and 3, `roster.log.2` entry 1: rotated as the handler
    rotates, the newest file without a number."""
    path = tmp_path / "roster.log"
    _write(path, _line(4, "ERROR", "entry 4\nTraceback (most recent call last):\n  boom"), _line(5))
    _write(tmp_path / "roster.log.1", _line(2, "WARNING"), _line(3))
    _write(tmp_path / "roster.log.2", "a line a writer without the formatter wrote\n", _line(1))
    return path


def _paged(log: pathlib.Path, **asked: object) -> server_log.Page:
    return server_log.page(log, server_log.Query(**asked))  # type: ignore[arg-type]


def _messages(shown: server_log.Page) -> list[str]:
    return [entry.message.split("\n")[0] for entry in shown.entries]


def test_the_entries_of_every_file_are_read_the_newest_first(log) -> None:
    shown = _paged(log, level="all", search="", number=1, size=100)

    assert _messages(shown) == ["entry 5", "entry 4", "entry 3", "entry 2", "entry 1"]
    assert shown.entries[1].message == "entry 4\nTraceback (most recent call last):\n  boom", "with its traceback"


def test_a_page_is_cut_from_every_file_and_says_where_it_is(log) -> None:
    second = _paged(log, level="all", search="", number=2, size=2)

    assert _messages(second) == ["entry 3", "entry 2"]
    assert (second.first, second.last, second.matching, second.newer, second.older) == (3, 4, 5, 1, 3)
    last = _paged(log, level="all", search="", number=3, size=2)
    assert (_messages(last), last.older) == (["entry 1"], None)


@pytest.mark.parametrize(
    ("level", "kept"), [("warning", ["entry 4", "entry 2"]), ("error", ["entry 4"]), ("all", None)]
)
def test_the_level_is_filtered_in_every_file_before_the_page_is_cut(log, level, kept) -> None:
    shown = _paged(log, level=level, search="", number=1, size=1)

    if kept is None:
        assert shown.matching == 5
    else:
        assert shown.matching == len(kept)
        assert _messages(shown) == kept[:1]


def test_the_search_ignores_case_and_reads_the_lines_after_the_first(log) -> None:
    assert _messages(_paged(log, level="all", search="BOOM", number=1, size=10)) == ["entry 4"]
    assert _paged(log, level="error", search="entry 2", number=1, size=10).matching == 0


def test_no_log_file_is_no_entry(tmp_path) -> None:
    shown = _paged(tmp_path / "roster.log", level="all", search="", number=1, size=100)

    assert (shown.entries, shown.matching, shown.newer, shown.older) == ([], 0, None, None)


def test_the_fifth_rotated_file_is_read_and_a_sixth_is_not(tmp_path) -> None:
    """The handler keeps five (`app.webapp`, `backupCount`)."""
    log = tmp_path / "roster.log"
    _write(log, _line(9))
    for n in range(1, 7):
        _write(tmp_path / f"roster.log.{n}", _line(9 - n, message=f"in .{n}"))

    assert _messages(_paged(log, level="all", search="", number=1, size=100))[-1] == "in .5"


def test_critical_is_kept_by_both_filters_and_an_unnamed_level_is_an_entry(tmp_path) -> None:
    log = tmp_path / "roster.log"
    _write(log, _line(1, "CRITICAL", "down"), _line(2, "Level 25", "unnamed"), _line(3, "DEBUG"))

    for level in ("warning", "error"):
        assert _messages(_paged(log, level=level, search="", number=1, size=10)) == ["down"]
    assert _messages(_paged(log, level="all", search="", number=1, size=10)) == ["entry 3", "unnamed", "down"]


def test_a_last_page_that_ends_on_a_multiple_of_the_size_offers_no_older(log) -> None:
    shown = _paged(log, level="all", search="", number=1, size=5)

    assert (len(shown.entries), shown.older) == (5, None)


def test_bytes_that_are_not_utf8_are_read_as_replacement_characters(tmp_path) -> None:
    log = tmp_path / "roster.log"
    log.write_bytes(_line(1, message="caf\xe9").encode("latin-1"))

    assert _messages(_paged(log, level="all", search="", number=1, size=10)) == ["caf\ufffd"]


def test_a_file_gone_before_it_is_opened_is_left_out(log, monkeypatch) -> None:
    """A rotation removes the oldest backup: what is listed may be gone by the time it is opened."""
    opened = pathlib.Path.open

    def open_unless_the_second(self, *args, **kwargs):
        if self.name == "roster.log.1":
            raise FileNotFoundError(self)
        return opened(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "open", open_unless_the_second)

    assert _messages(_paged(log, level="all", search="", number=1, size=100)) == [
        "entry 5",
        "entry 4",
        "entry 1",
    ]


def test_paging_holds_to_what_matched_when_it_began(log) -> None:
    """Logged since page 1 was read, an entry does not push page 2 down onto page 1's last ones."""
    first = _paged(log, level="all", search="", number=1, size=2)
    _write(log, _line(4), _line(5), _line(6, message="logged since"), _line(7, message="and this"))

    second = _paged(log, level="all", search="", number=2, size=2, seen=first.matching)

    assert (_messages(first), _messages(second)) == (["entry 5", "entry 4"], ["entry 3", "entry 2"])
    fresh = _paged(log, level="all", search="", number=1, size=2)
    assert _messages(fresh) == ["and this", "logged since"]


@pytest.fixture
def as_an_admin(monkeypatch, log):
    monkeypatch.setattr(config.get().logging, "file", str(log))


async def _page(authenticated_client, query: str = "") -> tuple[int, str]:
    response = await (await authenticated_client("ops-admin", "admin")).get(f"/admin/server-log{query}")
    return response.status_code, await response.get_data(as_text=True)


async def test_the_page_shows_a_page_and_links_the_older_one_with_the_filter(authenticated_client, as_an_admin) -> None:
    status, page = await _page(authenticated_client, "?level=warning&size=50")

    assert status == 200
    assert "Entries 1 to 2 of 2 matching the filter, the newest first" in page
    assert "entry 5" not in page and '<pre class="mb-0 log-message">entry 4\nTraceback' in page
    assert "Clear the filter" in page


async def test_older_keeps_the_filter_and_the_size(authenticated_client, as_an_admin, log) -> None:
    _write(log.with_name("roster.log.3"), *(_line(n) for n in range(60)))

    _, page = await _page(authenticated_client, "?q=entry&size=50")

    assert "/admin/server-log?level=all&amp;q=entry&amp;size=50&amp;page=2&amp;seen=" in page


async def test_a_filter_that_matches_nothing_says_so_and_offers_the_clear(authenticated_client, as_an_admin) -> None:
    _, page = await _page(authenticated_client, "?q=nothing-like-this")

    assert "No entry matches the filter." in page
    assert "No log data available." not in page


@pytest.mark.parametrize("query", ["?size=1000000", "?page=0", "?level=debug", "?q=" + "x" * 201])
async def test_a_query_outside_its_bounds_is_refused(authenticated_client, as_an_admin, query) -> None:
    status, _ = await _page(authenticated_client, query)

    assert status == 400


async def test_without_a_log_file_the_page_is_not_found(authenticated_client, as_an_admin, monkeypatch) -> None:
    monkeypatch.setattr(config.get().logging, "file", None)

    status, _ = await _page(authenticated_client)

    assert status == 404


async def test_past_the_last_page_it_says_so_and_links_the_newest(authenticated_client, as_an_admin) -> None:
    _, page = await _page(authenticated_client, "?level=warning&size=50&page=2&seen=2")

    assert "No entries on page 2: 2 entries match." in page
    assert '/admin/server-log?level=warning&amp;q=&amp;size=50&amp;page=1&amp;seen=2">The newest' in page
    assert 'href="/admin/server-log?size=50" class="btn btn-sm btn-link">Clear the filter' in page


async def test_newer_keeps_the_filter_and_the_count_seen(authenticated_client, as_an_admin, log) -> None:
    _write(log.with_name("roster.log.3"), *(_line(n % 60) for n in range(60)))

    _, page = await _page(authenticated_client, "?q=entry&size=50&page=2&seen=65")

    assert '/admin/server-log?level=all&amp;q=entry&amp;size=50&amp;page=1&amp;seen=65" rel="prev">Newer' in page


async def test_a_page_past_its_bound_is_refused_with_what_was_wrong(authenticated_client, as_an_admin) -> None:
    status, page = await _page(authenticated_client, "?page=100001")

    assert status == 400
    assert "Not an address this page takes" in page
    assert "page" in page.split('data-testid="bad-request-detail"', 1)[1].split("</pre>", 1)[0]
    assert "The failure has been logged" not in page
