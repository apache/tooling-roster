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

"""Where `/auth?logout=<uri>` and `/auth?login=<uri>` send a reader: a path on this site, or the home page.

The login still goes to the OAuth provider first, and the logout still ends the session; only where each
sends the reader on is checked (`app/oauth_endpoint.py`). asfquart answers a target it refuses with a 400,
which would strand the reader on a page of plain text, and for a logout after the session has ended.
"""

import urllib.parse

import asfquart.generics
import pytest

from app.oauth_endpoint import same_site_path

TARGETS = [
    ("https://evil.example/", "/"),
    ("//evil.example", "/"),
    ("/\\evil.example", "/"),
    ("/%2F%2Fevil.example", "/"),
    ("javascript:alert(1)", "/"),
    # the provider's own url is where only the login may send a reader: the provider sends them on
    ("https://oauth.apache.org/auth?state=x&redirect_uri=https://evil.example/", "/"),
    ("https://oauth.apache.org.evil.example/auth?x", "/"),
    # a path here, but one asfquart refuses: a format character, a line separator, more than it keeps
    ("/documentation\u200b", "/"),
    ("/documentation\u2028x", "/"),
    pytest.param("/" + "a" * 2100, "/", id="longer than asfquart keeps"),
    # this endpoint itself, which asfquart refuses as a login target
    ("/auth", "/"),
    ("/x/../auth", "/"),
    ("/documentation", "/documentation"),
    # a query of more than one parameter, which asfquart 0.2 quotes in the login redirect of a signed-out reader
    ("/admin/data?page_size=2&offset=1", "/admin/data?page_size=2&offset=1"),
]


class _Provider:
    """The OAuth provider's token endpoint, answering every code as bt's."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        pass

    async def __aenter__(self) -> _Provider:
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def get(self, url: str) -> _Provider:
        return self

    status = 200

    async def json(self) -> dict[str, object]:
        return {"uid": "bt", "fullname": "bt", "email": "bt@example.org", "isMember": True, "pmcs": [], "projects": []}


@pytest.mark.parametrize(("target", "followed"), TARGETS)
async def test_a_logout_ends_the_session_and_stays_on_this_site(authenticated_client, target, followed) -> None:
    client = await authenticated_client("bt")

    response = await client.get("/auth", query_string={"logout": target})

    assert response.status_code == 302
    assert response.headers["Location"] == followed
    # asfquart tells the browser to drop what it kept for the session; the redirect must not lose that
    assert response.headers.get("Clear-Site-Data") == '"cache", "cookies", "storage"'
    assert (await client.get("/api/me")).status_code == 401, "still signed in"


@pytest.mark.parametrize(("target", "followed"), TARGETS)
async def test_a_login_goes_to_the_provider_and_comes_back_to_this_site(
    running_app, monkeypatch, target, followed
) -> None:
    monkeypatch.setattr(asfquart.generics.aiohttp.client, "ClientSession", _Provider)
    client = running_app.test_client()

    response = await client.get("/auth", query_string={"login": target})

    assert response.status_code == 302
    location = response.headers["Location"]
    assert location.startswith("https://oauth.apache.org/auth?state=")
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query)["state"][0]

    response = await client.get("/auth", query_string={"code": "a-code", "state": state})

    assert response.status_code == 200, await response.get_data(as_text=True)
    assert response.headers["Refresh"] == f"0; url={followed}"
    assert (await client.get("/api/me")).status_code == 200, "signed in"


async def test_a_login_beside_a_logout_still_goes_to_the_provider(authenticated_client) -> None:
    """asfquart takes the login branch when both are asked, and that branch's redirect is the provider's."""
    client = await authenticated_client("bt")

    response = await client.get("/auth", query_string={"login": "/documentation", "logout": "https://evil.example/"})

    assert response.status_code == 302
    assert response.headers["Location"].startswith("https://oauth.apache.org/auth?state=")


@pytest.mark.parametrize(
    "target", ["/doc\numentation", "/\t/evil.example", "/a\\b", "/%5Cevil.example", "documentation", ""]
)
def test_anything_else_that_is_not_a_plain_path_goes_home(target) -> None:
    assert same_site_path(target) == "/"


@pytest.mark.parametrize("target", ["/", "/documentation", "/documentation?section=roles#top", "/a/b%20c"])
def test_a_path_on_this_site_is_kept(target) -> None:
    assert same_site_path(target) == target
