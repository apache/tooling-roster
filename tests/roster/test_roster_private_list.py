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

"""A body's private list: the one rule the roster's mail and BAT's committee page's Communications card share."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any

import pytest

from app import config, mail
from app.roster import feed, invitations, notices, store
from app.roster.record import Body, Kind, Membership, private_list
from app.roster.tables import Invitation, RosterChange

if TYPE_CHECKING:
    from email.message import EmailMessage

# a PMC whose site is a page on the Foundation's own: www is nobody's list
ON_WWW = Body(
    id="boyau",
    kind=Kind.PMC,
    name="Boyau",
    chair="zulalila",
    site="https://www.apache.org/boyau/",
    pmc=[Membership(uid="zulalila")],
)


def _private_list(body: Body) -> str | None:
    return private_list(body.id, body.kind, body.site)


@pytest.fixture(autouse=True)
def _the_feed_answers(app, board_records_fake, monkeypatch) -> None:
    """The board records feed answers, with nothing published, for the read that seeds the roster."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)


@pytest.fixture
async def bodies(running_app) -> Any:
    """The roster's bodies seeded from the fixture's committee-info."""
    async with running_app.app_context():
        async with store.LOCK:
            await feed.ensure_seeded()
        yield (await store.load()).bodies


@pytest.mark.parametrize(
    ("body_id", "address"),
    [
        ("brand", "trademarks@apache.org"),
        ("fundraising", "fundraising-private@apache.org"),
        ("infrastructure", "private@infra.apache.org"),
        ("marketingandpublicity", "markpub@apache.org"),
        ("tac", "tac@apache.org"),
        ("diversity", "diversity@apache.org"),
        ("dataprivacy", "privacy@apache.org"),
        ("boyau", "private@boyau.apache.org"),
    ],
)
async def test_only_a_pmcs_private_list_is_named_after_its_site(bodies, body_id: str, address: str) -> None:
    assert _private_list(bodies[body_id]) == address


async def test_no_body_has_a_private_list_on_www(bodies) -> None:
    named = {body_id: _private_list(body) for body_id, body in bodies.items()}

    assert [body_id for body_id, address in named.items() if address is not None and "@www." in address] == []
    assert _private_list(ON_WWW) is None


@pytest.mark.parametrize(
    ("site", "address"),
    [("https://WWW.apache.org/boyau/", None), ("https://BOYAU.apache.org/", "private@boyau.apache.org")],
)
def test_a_site_names_its_list_whatever_case_its_host_is_written_in(site: str, address: str | None) -> None:
    assert private_list("boyau", Kind.PMC, site) == address


async def test_a_notice_about_a_pmc_on_www_is_told_to_nobody(app) -> None:
    change = RosterChange(
        body_id="boyau",
        body_kind="pmc",
        body_name="Boyau",
        change="committer-joined",
        uid="newbie",
        at=datetime.datetime(2025, 6, 20, 12, 0, tzinfo=datetime.UTC),
        source="api",
        by="jorn",
    )

    assert await notices.notice_of(change, ON_WWW) is None


async def test_an_invitation_to_a_pmc_on_www_copies_no_list(running_app, monkeypatch) -> None:
    sent: list[EmailMessage] = []

    async def deliver(email: EmailMessage) -> frozenset[str]:
        sent.append(email)
        return frozenset()

    monkeypatch.setattr(mail, "deliver", deliver)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    invitation = Invitation(
        id="inv-www", body_id="boyau", name="Jane Doe", email="jane@example.org", pmc=True, by="zulalila"
    )

    async with running_app.app_context():
        await invitations.invite(invitation, ON_WWW, "Zula Purdy")

    [email] = sent
    assert (email["To"], email["Cc"]) == ("Jane Doe <jane@example.org>", None)
