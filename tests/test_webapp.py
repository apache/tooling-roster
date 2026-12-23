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

import re
import warnings

import pytest
import sqlalchemy

from app import db
from tests.fakes.roles import holding


async def test_the_database_is_migrated_to_head_at_startup(running_app):
    async with db.session() as session:
        revision = (await session.execute(sqlalchemy.text("SELECT version_num FROM alembic_version"))).scalar_one()

    assert revision == "0010"


async def test_home_offers_a_sign_in_to_somebody_signed_out(running_app):
    response = await running_app.test_client().get("/")

    assert response.status_code == 200
    page = await response.get_data(as_text=True)
    # the closing quote: a bare / with no query leaves no encoded "?" behind it
    assert '/auth?login=/"' in page
    assert 'id="role-summary"' not in page


async def test_the_test_login_does_not_exist_outside_the_e2e_harness(running_app, monkeypatch):
    monkeypatch.delenv("ROSTER_E2E")

    response = await running_app.test_client().get("/e2e/login/ada")

    assert response.status_code == 404


async def test_home_says_who_is_signed_in_and_why_it_lists_no_bodies(authenticated_client):
    """The suite's configuration has no working copy, and nothing answers for the board records feed, which the
    record's first reading asks first: the page says so (503). Listed, the bodies are tests/roster/test_pages.py's."""
    client = await authenticated_client("ada", "secretary")

    response = await client.get("/")
    page = await response.get_data(as_text=True)

    assert response.status_code == 503
    assert "data-roles='[\"secretary\"]'" in page
    assert 'data-testid="unreadable"' in page
    assert "the board records feed" in page


async def test_a_login_grants_its_roles_to_that_session_alone(authenticated_client):
    granted = await authenticated_client("zed", "secretary")
    plain = await authenticated_client("zed")

    assert (await (await granted.get("/api/me")).get_json())["roles"] == ["secretary"]
    assert (await (await plain.get("/api/me")).get_json())["roles"] == []


async def test_the_documentation_is_refused_to_somebody_without_a_role(authenticated_client, monkeypatch):
    holding(monkeypatch, known=("zed",))
    client = await authenticated_client("zed")

    response = await client.get("/documentation")

    assert response.status_code == 403
    assert "can read the documentation" in await response.get_data(as_text=True)


async def test_a_uid_the_roster_does_not_know_is_refused_without_a_role_named(authenticated_client, monkeypatch):
    """As every `require_role` of asfauthz refuses it: no account the directory knows, so nothing to tell it. The
    accounts read, and the uid not among them: unread, the answer is a 503 (`roles.RolesUnreadError`)."""
    holding(monkeypatch, known=["zed"])
    client = await authenticated_client("nobody-here")

    for path, refusal in (("/documentation", "can read the documentation"), ("/admin/data", "can see the admin pages")):
        response = await client.get(path)
        assert response.status_code == 403
        assert refusal not in await response.get_data(as_text=True)


async def test_an_admin_can_read_the_documentation_and_holds_only_the_admin_section(authenticated_client):
    client = await authenticated_client("zed", roles="admin")

    response = await client.get("/documentation")

    assert response.status_code == 200
    page = await response.get_data(as_text=True)
    assert page.count('data-doc-mine="true"') == 1
    assert re.search(r'data-doc-section="admin"\s+data-doc-mine="true"', page), "the one marked is the admin's"


async def test_the_documentation_marks_the_sections_the_reader_holds(authenticated_client):
    client = await authenticated_client("ada", "secretary")

    response = await client.get("/documentation")

    assert response.status_code == 200
    page = await response.get_data(as_text=True)
    assert 'data-doc-section="secretary"' in page
    assert page.count('data-doc-mine="true"') == 1
    assert re.search(r'data-doc-section="secretary"\s+data-doc-mine="true"', page), "the one marked is theirs"
    assert 'data-doc-section="admin"' in page


async def test_the_admin_pages_are_refused_to_a_secretary(authenticated_client):
    client = await authenticated_client("ada", "secretary")

    assert (await client.get("/admin/server-status")).status_code == 403
    assert (await client.get("/admin/data")).status_code == 403


async def test_an_admin_sees_the_server_status_and_the_data_browser(authenticated_client, monkeypatch):
    holding(monkeypatch, admins=("eve", "zed"), secretaries=("ada",))
    client = await authenticated_client("zed", "admin")

    status = await client.get("/admin/server-status")
    assert status.status_code == 200
    text = await status.get_data(as_text=True)
    assert "0010" in text
    # Admin is told how many Secretaries there are, never who: the uid is the Secretary's own
    assert "1 read from the roster" in text
    assert re.search(r"\bada\b", text) is None
    # the sidebar reaches the data browser, and the page carries no second link to it
    sidebar = text[text.index('<nav id="app-sidebar"') : text.index("</nav>")]
    assert 'href="/admin/data"' in sidebar
    assert 'href="/admin/data"' not in text.replace(sidebar, "")

    browser = await client.get("/admin/data")
    assert browser.status_code == 200
    page = await browser.get_data(as_text=True)
    assert 'href="/admin/data/rosterbody"' in page
    assert 'href="/admin/data/invitation"' not in page

    assert (await client.get("/admin/data/nothing_by_this_name")).status_code == 404


async def test_the_api_refuses_somebody_signed_out_rather_than_sending_a_fetch_to_oauth(running_app):
    """403, as the shared `API` blueprint answers each of asfquart's refusals (`asfauthz.quart.api`), as plain text."""
    response = await running_app.test_client().get("/api/me")

    assert (response.status_code, response.content_type) == (403, "text/plain; charset=utf-8")


async def test_every_response_carries_the_security_headers(running_app):
    response = await running_app.test_client().get("/")

    policy = response.headers["Content-Security-Policy"]
    assert "script-src 'self' 'nonce-" in policy
    assert "frame-ancestors 'none'" in policy
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["X-Content-Type-Options"] == "nosniff"


async def test_an_unknown_page_is_a_404_page(running_app):
    response = await running_app.test_client().get("/no/such/page")

    assert response.status_code == 404
    assert 'data-testid="error-message"' in await response.get_data(as_text=True)


@pytest.mark.parametrize("roles", ["", "secretary", "admin"])
async def test_every_reader_is_told_alike_that_there_are_no_bodies_to_list(authenticated_client, roles):
    """Whatever their role, where the record cannot be read; listed, by role, the bodies are tests/roster's."""
    response = await (await authenticated_client("zed", roles=roles)).get("/")

    assert response.status_code == 503
    assert 'data-testid="unreadable"' in await response.get_data(as_text=True)


@pytest.mark.parametrize("path", ["/admin/server-status", "/admin/data"])
async def test_the_admin_pages_are_not_served_to_somebody_signed_out(running_app, path):
    response = await running_app.test_client().get(path)

    assert response.status_code != 200
    assert response.status_code in (302, 401, 403)


@pytest.mark.parametrize("value", ["0", "true", "", "yes"])
async def test_the_test_login_is_on_only_for_one(running_app, monkeypatch, value):
    monkeypatch.setenv("ROSTER_E2E", value)

    assert (await running_app.test_client().get("/e2e/login/ada")).status_code == 404


async def test_hsts_is_sent_on_a_real_host_and_not_on_loopback(running_app):
    client = running_app.test_client()

    real = await client.get("/", headers={"Host": "roster.apache.org"})
    loopback = await client.get("/", headers={"Host": "localhost"})

    assert "max-age=" in real.headers["Strict-Transport-Security"]
    assert "Strict-Transport-Security" not in loopback.headers


async def test_the_session_cookie_is_sent_same_site(running_app):
    response = await running_app.test_client().get("/e2e/login/ada?roles=secretary")

    cookies = response.headers.getlist("Set-Cookie")
    assert cookies, "the test login sets a session"
    assert all("SameSite=Lax" in cookie for cookie in cookies)


async def test_a_bundle_that_is_not_there_is_never_cached(running_app):
    """A hashed bundle is immutable once it exists; the 404 before the next build must not be kept."""
    response = await running_app.test_client().get("/assets/bundled/not-built-yet.js")

    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"


async def test_a_bundle_that_is_there_is_cached_for_good(running_app, tmp_path, monkeypatch):
    """Its name changes with what it holds, so a bundle that exists never changes."""
    from app.client import CLIENT

    (tmp_path / "bundled").mkdir()
    (tmp_path / "bundled" / "page-abc123.js").write_text("export {};\n")
    monkeypatch.setattr(CLIENT, "static_folder", str(tmp_path))
    response = await running_app.test_client().get("/assets/bundled/page-abc123.js")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=31536000, immutable"


async def test_me_says_who_is_asking_and_nothing_more(authenticated_client):
    client = await authenticated_client("ada", "secretary")

    assert await (await client.get("/api/me")).get_json() == {"uid": "ada", "roles": ["secretary"]}


async def test_a_vendor_file_that_is_not_there_is_never_cached(running_app):
    """Every error under /assets/ is no-store, not only a bundle's."""
    response = await running_app.test_client().get("/assets/vendor/css/not-there.css")

    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(("roles", "path"), [("", "/"), ("secretary", "/"), ("secretary", "/api/me")])
async def test_a_session_is_read_by_the_names_asfquart_keeps(authenticated_client, roles: str, path: str) -> None:
    """asfquart deprecates what it means to remove: `isRoot` and the like for `is_root`. A role read by the
    old name would end every session's roles once it goes."""
    client = await authenticated_client("ada", roles)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        await client.get(path)

    # By message, not by the file a warning is attributed to: asfquart warns with stacklevel=2, which names
    # the caller here
    assert [
        str(w.message)
        for w in caught
        if issubclass(w.category, DeprecationWarning)
        and ("asfquart" in str(w.message) or "ClientSession" in str(w.message))
    ] == []


def _sidebar(page: str) -> str:
    return page[page.index('<nav id="app-sidebar"') : page.index("</nav>")]


def _sidebar_links(page: str) -> list[str]:
    """The pages the sidebar offers, by the name each link carries."""
    return re.findall(r'class="sidebar-link[^"]*"\s+aria-label="([^"]+)"', _sidebar(page))


async def test_the_sidebar_offers_each_reader_the_pages_they_may_open(running_app, authenticated_client):
    signed_out = await (await running_app.test_client().get("/")).get_data(as_text=True)
    assert _sidebar_links(signed_out) == ["Home", "Org chart"], "the chart is for anybody"
    assert "Sign in</a>" in _sidebar(signed_out) and "Administration" not in signed_out

    secretary = await (await (await authenticated_client("ada", "secretary")).get("/")).get_data(as_text=True)
    assert _sidebar_links(secretary) == ["Home", "Org chart", "Committee-info edits", "Documentation"]
    assert "<code>ada</code>" in _sidebar(secretary) and "Administration" not in secretary
    # the reader by uid alone: the test login's name for ada is "Named ada"
    assert "Named ada" not in secretary

    nobody = await (await (await authenticated_client("zed")).get("/")).get_data(as_text=True)
    assert _sidebar_links(nobody) == ["Home", "Org chart"], (
        "a signed-in reader with no role is offered no Committee-info edits and no Documentation link"
    )

    admin = await (await (await authenticated_client("zed", "admin")).get("/admin/data")).get_data(as_text=True)
    assert _sidebar_links(admin) == [
        "Home",
        "Org chart",
        "Committee-info edits",
        "Documentation",
        "Data browser",
        "Server status",
        "Server logs",
        "Banner and read-only",
        "Roster operations",
    ]
    assert re.search(r'aria-label="Data browser"[^>]*aria-current="page"', admin), "the page open is marked"


async def test_signing_in_returns_to_the_page_with_its_query_as_one_value(running_app):
    page = await (await running_app.test_client().get("/nothing-here?table=x&logout=/y")).get_data(as_text=True)

    assert "/auth?login=/nothing-here%3Ftable%3Dx%26logout%3D/y" in page

    # the link in the home page's own text, which the sidebar's does not stand in for
    home = await (await running_app.test_client().get("/?x=1")).get_data(as_text=True)
    assert "/auth?login=/%3Fx%3D1" in home[home.index("<main") :]
