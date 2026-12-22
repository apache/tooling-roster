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

import re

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
