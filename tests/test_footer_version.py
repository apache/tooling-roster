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

"""What the footer says this build is, and where it sends a reader who asks: the one place an instance states its
own version, which tells a development instance from production and says which build a report came from."""

import pathlib
import re

import dunamai
import pytest

from app import version
from app.version import COMMIT, REPOSITORY_URL, UNDEFINED, VERSION, get_commit_url


def _footer_version(body: str) -> str:
    """The element the footer states the version in, whitespace and all: djlint reformats the template, and stray
    whitespace inside `code` is rendered."""
    match = re.search(r'<code id="service-version">(.*?)</code>', body, re.DOTALL)
    assert match is not None, "the page has no footer version element"
    return match.group(1)


async def test_the_footer_links_the_commit_in_this_repository(running_app) -> None:
    body = await (await running_app.test_client().get("/")).get_data(as_text=True)

    assert _footer_version(body) == f'<a href="{REPOSITORY_URL}/commit/{COMMIT}">{VERSION}</a>'
    assert "This is Roster version" in body


async def test_a_build_with_no_commit_states_its_version_without_a_link(running_app) -> None:
    """Rendered from what a build with no git behind it gives: the suite runs inside a checkout, so a page never
    takes this branch."""
    async with running_app.app_context():
        template = running_app.jinja_env.get_template("includes/footer.html")
        rendered = await template.render_async(commit_url=get_commit_url(UNDEFINED), version=UNDEFINED)

    assert _footer_version(rendered) == UNDEFINED


def test_a_commit_that_was_determined_has_somewhere_to_be_read() -> None:
    assert get_commit_url(UNDEFINED) is None
    assert get_commit_url("c833bcc1") == "https://github.com/apache/tooling-roster/commit/c833bcc1"


@pytest.mark.parametrize(
    ("read", "stated"),
    [
        # between tags, uncommitted changes: the next minor release, the commits since the tag, and the commit
        (
            dunamai.Version("0.0.0", distance=62, commit="9762bb4", dirty=True),
            ("v0.1.0.dev62-9762bb4+dirty", "9762bb4"),
        ),
        (dunamai.Version("0.4.1", distance=3, commit="abc1234"), ("v0.5.0.dev3-abc1234", "abc1234")),
        # at a tag: the tag alone
        (dunamai.Version("1.2.0", distance=0, commit="def5678"), ("v1.2.0", "def5678")),
    ],
)
def test_the_version_and_the_commit_read_from_git(monkeypatch, read: dunamai.Version, stated: tuple[str, str]) -> None:
    monkeypatch.setattr(dunamai.Version, "from_git", lambda **_kwargs: read)

    assert version._from_git() == stated


def test_git_is_read_in_the_checkout_this_file_is_in(monkeypatch) -> None:
    """Not in the process's working directory, which may be another checkout - and another repository's commit."""
    asked: list[object] = []

    def from_git(**kwargs: object) -> dunamai.Version:
        asked.append(kwargs.get("path"))
        return dunamai.Version("0.0.0", distance=1, commit="abc1234")

    monkeypatch.setattr(dunamai.Version, "from_git", from_git)
    version._from_git()

    assert asked == [pathlib.Path(version.__file__).resolve().parent.parent]


def test_the_app_holds_the_version_and_the_commit_git_gives_in_that_order() -> None:
    """Read again here, git may say `+dirty` where it did not as the app was built: a hook that formats files
    in place runs beside the suite."""
    held = (version.VERSION.removesuffix("+dirty"), version.COMMIT)
    read = version._from_git() or (UNDEFINED, UNDEFINED)

    assert held == (read[0].removesuffix("+dirty"), read[1])
