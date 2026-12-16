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

"""An HTTP Basic header signs nobody in, and is never checked against LDAP.

asfquart's answer to one, where it is switched on, is to bind to ASF's LDAP as the user named in it: a
password oracle in front of LDAP, on every request. asfquart 0.2 leaves it off unless `construct` is asked
for it, and `create_app` does not ask. These hold that with an LDAP library installed, which a reader of
the roster's own will bring.
"""

import base64

import asfquart.ldap
import pytest

_BASIC = {"Authorization": "Basic " + base64.b64encode(b"jorn:secret").decode()}


@pytest.fixture
def directory_accepts_any_login(monkeypatch) -> list[str]:
    """asfquart's LDAP client, answering every login as the directory would for an owner of tooling, with
    LDAP supported. What it returns is who asked, so that a test can tell a login refused from one never
    tried."""
    asked: list[str] = []

    class AcceptingClient:
        def __init__(self, username: str, _password: str) -> None:
            asked.append(username)

        async def get_affiliations(self) -> dict[str, list[str]]:
            return {asfquart.ldap.DEFAULT_OWNER_ATTR: ["tooling"], asfquart.ldap.DEFAULT_MEMBER_ATTR: ["tooling"]}

    monkeypatch.setattr(asfquart.ldap, "LDAP_SUPPORTED", True)
    monkeypatch.setattr(asfquart.ldap, "LDAPClient", AcceptingClient)
    return asked


async def test_a_page_read_with_a_basic_header_is_read_signed_out(running_app, directory_accepts_any_login) -> None:
    response = await running_app.test_client().get("/", headers=_BASIC)

    assert response.status_code == 200, await response.get_data(as_text=True)
    assert "/auth?login=/" in await response.get_data(as_text=True), "offered a sign-in"
    assert directory_accepts_any_login == [], "asfquart was asked to check the header at all"


async def test_an_api_read_with_a_basic_header_is_refused(running_app, directory_accepts_any_login) -> None:
    response = await running_app.test_client().get("/api/me", headers=_BASIC)

    # 403, as the shared `API` blueprint answers each of asfquart's refusals (`asfauthz.quart.api`)
    assert response.status_code == 403, await response.get_data(as_text=True)
    assert directory_accepts_any_login == [], "asfquart was asked to check the header at all"


@pytest.mark.parametrize("scheme", ["Digest username=jorn", "Negotiate YWJj"])
@pytest.mark.parametrize(("path", "status"), [("/", 200), ("/api/me", 403)])
async def test_another_authorization_scheme_is_read_signed_out(
    running_app, scheme: str, path: str, status: int
) -> None:
    """asfquart answers a scheme it has no login for with a 501, from the session read of every page."""
    response = await running_app.test_client().get(path, headers={"Authorization": scheme})

    assert response.status_code == status, await response.get_data(as_text=True)
    if status == 200:
        assert "/auth?login=/" in await response.get_data(as_text=True), "offered a sign-in"
