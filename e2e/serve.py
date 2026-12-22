#!/usr/bin/env python3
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

"""Launch the app for end-to-end (Playwright) tests.

This serves the app over plain HTTP with e2e/e2e-config.yaml, whose state directory is the
gitignored state-e2e/, thrown away at every start so a run begins clean. It sets ROSTER_E2E=1 so
the dev-only /e2e/login/<uid> route is enabled (see app/client/routes.py), which lets
Playwright sign in as any uid with any role without going through ASF OAuth.

The roster reads the fixture's files (tests/data/wc), which this checks out into the state directory as
its working copy, and asks two services, which this answers on loopback itself (`_Services`): the board records
feed, with nothing published and one decision, and the directory, with an account for each person committee-info
names, and no name of its own for any of them - the roster names them as the files write them.

Run from the repository root:  python e2e/serve.py
"""

import datetime
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import threading
import urllib.parse
from typing import ClassVar

import uvloop

# Enable the dev-only test-login route before the app is constructed.
os.environ["ROSTER_E2E"] = "1"

# When launched as `python e2e/serve.py` (e.g. Playwright's webServer in CI), sys.path[0] is
# the e2e/ directory, so the top-level `app` package is not importable. Put the repository
# root on the path before importing it.
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

import app.config  # noqa: E402
import app.webapp  # noqa: E402  (must follow the ROSTER_E2E env var and sys.path setup)

FILES = REPO_ROOT / "tests" / "data" / "wc"
DECIDED = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=34)).date().isoformat()
"""The meeting that decided the chair change the e2e server keeps (`_keep_some_readbacks`): before it was read back."""


def _check_out_the_files(working_copy: pathlib.Path) -> None:
    """The fixture's files in a repository beside `working_copy`, checked out there as a deployment lays it out."""
    repo = working_copy.parent / "files-repository"
    working_copy.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["svnadmin", "create", str(repo)], check=True)
    subprocess.run(["svn", "import", "-q", str(FILES), f"file://{repo}", "-m", "the fixture's files"], check=True)
    for part in ("committers", "incubator"):
        subprocess.run(["svn", "checkout", "-q", f"file://{repo}/{part}", str(working_copy / part)], check=True)


def _accounts() -> list[dict[str, object]]:
    """An account for each uid committee-info names (`<uid@...>`), as the directory answers them, in uid order."""
    written = (FILES / "committers" / "board" / "committee-info.txt").read_text(encoding="utf-8")
    uids = sorted(set(re.findall(r"<([^@>\s]+)@", written)))
    return [{"uid": uid, "name": None, "mail": [f"{uid}@apache.org"]} for uid in uids]


class _Services(http.server.BaseHTTPRequestHandler):
    """The board records feed and the directory, as the roster asks them: nothing published, one decision, no
    appointment, the accounts of the people committee-info names, and nobody in a group. Anything else is 404, as a
    route neither has."""

    ANSWERS: ClassVar[dict[str, object]] = {
        "/api/board-records/publications": [],
        # the decision behind the chair change `_keep_some_readbacks` keeps: looked for again, it is found again
        "/api/board-records/decisions": [
            {
                "id": 1,
                "origin": "derived",
                "agenda_id": DECIDED,
                "decided_on": DECIDED,
                "entity_id": "arbustum",
                "title": "Change the Apache Arbustum Project Chair",
                "outcome": "approved",
                "changes": [{"change_type": "ChangeCommitteeChair", "payload": {"project": "arbustum", "chair": "bt"}}],
                "reports_to": None,
            }
        ],
        "/api/board-records/appointments": [],
        "/api/directory/people": _accounts(),
    }

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        answer = self.ANSWERS.get(path, [] if path.startswith("/api/directory/groups/") else None)
        body = json.dumps(answer if answer is not None else "not found").encode()
        self.send_response(200 if answer is not None else 404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:
        del format, args


def _keep_some_readbacks(application: object) -> None:
    """Three edits read back from committee-info, kept as the roster keeps them, for the page that lists them
    (e2e/tests/readbacks.spec.ts): the feed's stub publishes nothing, and the fixture's files are read once, so the
    roster finds none of its own. A chair changed with the decision found, which the feed's stub answers when the
    roster looks again (e2e/tests/operations.spec.ts); a body ended with none; and an edit read while the decisions
    could not be read, over a year ago, which looking again does not reach, whichever spec runs first."""
    from app.roster import service
    from app.roster.tables import RosterReadback

    # a month ago, and the one not checked over a year ago: relative to today, so that what looking again finds is the
    # same on any day (e2e/tests/operations.spec.ts)
    at = (datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=32)).replace(hour=9, minute=30, second=0)
    rows = [
        RosterReadback(
            body_id="cheverel",
            body_name="Cheverel",
            change="established",
            summary="listed as a PMC",
            checked=False,
            at=at - datetime.timedelta(days=400),
        ),
        RosterReadback(
            body_id="boyau",
            body_name="Boyau",
            change="ended",
            summary="no longer listed as a PMC",
            at=at,
        ),
        RosterReadback(
            body_id="arbustum",
            body_name="Arbustum",
            change="chair",
            summary="chair zulalila to bt",
            was="zulalila",
            now="bt",
            decision_id=1,
            decision_title="Change the Apache Arbustum Project Chair",
            decision_agenda=DECIDED,
            decision_says_who=True,
            at=at + datetime.timedelta(days=2),
        ),
    ]

    @application.before_serving  # type: ignore[attr-defined]
    async def keep() -> None:
        await service.save_roster_readbacks(rows)


def _serve_the_services(url: str) -> None:
    where = urllib.parse.urlsplit(url)
    server = http.server.ThreadingHTTPServer((where.hostname or "127.0.0.1", where.port or 80), _Services)
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main(config_path: str = "e2e/e2e-config.yaml") -> None:
    uvloop.install()

    app_config = app.config.load_app_config(REPO_ROOT / config_path)
    # A database a previous run left behind would carry its rows into this one. Only a
    # directory named for this harness: whatever else a config names is not ours to delete.
    state_dir = REPO_ROOT / app_config.base.state_dir
    if not state_dir.name.startswith("state-e2e"):
        raise SystemExit(f"refusing to clear {state_dir}: the e2e state directory is state-e2e")
    shutil.rmtree(state_dir, ignore_errors=True)
    if app_config.roster.working_copy is not None:
        _check_out_the_files(REPO_ROOT / app_config.roster.working_copy)
    _serve_the_services(app_config.board_records.url)

    application = app.webapp.create_app(str(REPO_ROOT), config_path, development=True)
    # The e2e server runs over plain HTTP, so the session cookie must not be
    # marked Secure (a Secure cookie is never sent back over HTTP), and so cannot carry the
    # `__Host-` prefix asfquart gives its name, which a browser refuses without Secure.
    application.config["SESSION_COOKIE_SECURE"] = False
    application.config["SESSION_COOKIE_NAME"] = "session"
    _keep_some_readbacks(application)

    server_config = app.config.get().server
    application.run(
        host=server_config.host,
        port=server_config.port,
        use_reloader=False,
        debug=True,
    )


if __name__ == "__main__":
    # a config of its own, as scripts/run-preview.sh gives one
    main(*sys.argv[1:2])
