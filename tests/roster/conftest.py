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
"""What every test of the roster stands on: a working copy of its own, of the fixture's committee-info and
podlings.xml (`tests/data/wc`), laid out as a deployment lays it out (`roster.working_copy`); and the directory and
the board records feed on loopback, for a test that asks them (`directory_fake`, `board_records_fake`).

The working copy is the fixture's files in a repository of their own, checked out once per run and copied for each
test, repository and all, so that what one test commits no other test sees.
"""

from __future__ import annotations

import pathlib
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from tests.fakes.board_records import BoardRecordsFake
    from tests.fakes.directory import DirectoryFake

DATA: pathlib.Path = pathlib.Path(__file__).resolve().parent.parent / "data" / "wc"
"""The fixture's files, laid out as the roster's working copy is."""

PARTS: tuple[str, ...] = ("committers", "incubator")
"""The working copy's parts, each checked out on its own as a deployment checks them out."""


def svn(*args: str) -> str:
    """A command of svn's, or of svnadmin's, which fails the test where it fails."""
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


@pytest.fixture(scope="session")
def _pristine(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    """The fixture's files in a repository (`repo`), and checked out (`wc`), once per run."""
    root = tmp_path_factory.mktemp("roster-pristine")
    repo = root / "repo"
    svn("svnadmin", "create", str(repo))
    svn("svn", "import", "-q", str(DATA), f"file://{repo}", "-m", "the files as the roster first saw them")
    for part in PARTS:
        svn("svn", "checkout", "-q", f"file://{repo}/{part}", str(root / "wc" / part))
    return root


@pytest.fixture
def repository(_pristine: pathlib.Path, tmp_path: pathlib.Path) -> str:
    """This test's own copy of the repository the working copy is of, by its url."""
    shutil.copytree(_pristine / "repo", tmp_path / "repo")
    return f"file://{tmp_path / 'repo'}"


@pytest.fixture
def working_copy(_pristine: pathlib.Path, repository: str, tmp_path: pathlib.Path) -> pathlib.Path:
    """This test's own working copy, of its own repository (`repository`), at `roster.working_copy`."""
    root = tmp_path / "roster"
    shutil.copytree(_pristine / "wc", root)
    for part in PARTS:
        svn("svn", "relocate", f"file://{_pristine / 'repo'}/{part}", f"{repository}/{part}", str(root / part))
    return root


@pytest.fixture
def services(working_copy: pathlib.Path) -> dict[str, dict[str, str]]:
    """As the suite's own (`tests/conftest.py`), and the roster's working copy beside them."""
    nowhere = {"url": "http://127.0.0.1:1"}
    return {
        "agenda": nowhere,
        "directory": nowhere,
        "board_records": nowhere,
        "roster": {"working_copy": str(working_copy)},
    }


@pytest.fixture(autouse=True)
def _no_names_from_another_test(monkeypatch: pytest.MonkeyPatch) -> None:
    """The names the directory gave last, which rendering keeps in the module (`rendering._DIRECTORY_NAMES`): none,
    so that a test is not named by what the one before it asked."""
    from app.roster import rendering

    monkeypatch.setattr(rendering, "_DIRECTORY_NAMES", {})


@pytest.fixture
async def directory_fake() -> AsyncIterator[DirectoryFake]:
    """The directory on loopback, knowing nobody until a test loads a case or adds an account."""
    from tests.fakes.directory import DirectoryFake

    async with DirectoryFake() as fake:
        yield fake


@pytest.fixture
async def board_records_fake() -> AsyncIterator[BoardRecordsFake]:
    """The board records feed on loopback, with nothing published or recorded until a test loads a case or
    publishes, decides or appoints."""
    from tests.fakes.board_records import BoardRecordsFake

    async with BoardRecordsFake() as fake:
        yield fake
