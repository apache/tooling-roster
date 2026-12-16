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

"""The roster's invitations: who may make them, what the mail says and to whom, where they are kept, and
how the events move one on."""

from __future__ import annotations

import json
import logging
import pathlib
from email.utils import formataddr
from typing import TYPE_CHECKING, Any

import pytest
from asfauthz.quart import service_http

from app import config, mail
from app.directory import client as directory
from app.roster import invitations, store
from app.roster import roles as roster_roles
from tests.fakes import roles
from tests.fakes.serving import answering, nowhere

if TYPE_CHECKING:
    from collections.abc import Callable
    from email.message import EmailMessage

    from tests.fakes.directory import DirectoryFake

CANDIDATE = {"name": "Jane Doe", "email": "jane@example.org", "pmc": True, "vote": "https://lists.apache.org/thread/x"}
EXAMPLES = pathlib.Path(__file__).parents[2] / "schema" / "events" / "examples"


@pytest.fixture(autouse=True)
def _the_directory_answers(app, directory_fake, board_records_fake, monkeypatch) -> None:
    """The directory answers, and knows nobody until a test adds an account. Those who sign in with no role the test
    login grants have accounts all the same, and the roles are not read again from the directory, which would know
    nobody. The board records feed answers, with nothing published, for the first read that seeds the roster."""
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    roles.holding(monkeypatch, known=["zulalila", "jorn"])

    async def held() -> None:
        pass

    monkeypatch.setattr(roster_roles, "refresh", held)


@pytest.fixture
def sent(monkeypatch) -> list[EmailMessage]:
    """Every invitation mailed, with somewhere to mail it."""
    mailed: list[EmailMessage] = []

    async def deliver(email: EmailMessage) -> frozenset[str]:
        mailed.append(email)
        return frozenset()

    monkeypatch.setattr(mail, "deliver", deliver)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    return mailed


async def _chair(authenticated_client) -> Any:
    """zulalila chairs Boyau in the fixture, whose site names its lists."""
    return await authenticated_client("zulalila")


async def test_a_pmc_member_reads_the_invitation_before_it_goes_and_nothing_is_kept(authenticated_client, sent) -> None:
    chair = await _chair(authenticated_client)

    drafted = await chair.post("/api/roster/record/boyau/invitations/draft", json=CANDIDATE)

    assert drafted.status_code == 200, await drafted.get_data(as_text=True)
    mail_text = await drafted.get_json()
    assert (mail_text["to"], mail_text["cc"]) == ("Jane Doe <jane@example.org>", "private@boyau.apache.org")
    assert mail_text["subject"] == "Invitation to become a committer of Apache Boyau and a member of its PMC"
    assert "You are also invited to become a member of the Apache Boyau PMC." in mail_text["text"]
    assert (sent, await (await chair.get("/api/roster/record/boyau/invitations")).get_json()) == ([], [])


async def test_the_invitation_is_mailed_from_the_member_with_the_private_list_copied(
    authenticated_client, sent
) -> None:
    chair = await _chair(authenticated_client)

    invited = await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)

    assert invited.status_code == 200, await invited.get_data(as_text=True)
    [email] = sent
    assert (email["From"], email["To"], email["Cc"]) == (
        "Zula Purdy <zulalila@apache.org>",
        "Jane Doe <jane@example.org>",
        "private@boyau.apache.org",
    )
    [listed] = await (await chair.get("/api/roster/record/boyau/invitations")).get_json()
    assert (listed["state"], listed["mailed"], listed["by"], listed["vote"]) == (
        "invited",
        True,
        "zulalila",
        CANDIDATE["vote"],
    )


def _unanswered(why: str) -> Callable[[DirectoryFake], None]:
    """The directory answering who has an address, and asked for the member, raising as its client raises for `why`."""

    def holding(_fake: DirectoryFake) -> None:
        raise service_http.UnavailableError(why)

    return holding


def _refusing(_fake: DirectoryFake) -> None:
    """The directory answering who has an address, and refusing to say who the member is."""
    raise service_http.RefusedError(401, "Unauthorized")


@pytest.mark.parametrize(
    ("holding", "signed"),
    [
        (
            lambda fake: fake.add("zulalila", "Zula of LDAP", "zulalila@example.org"),
            "Zula of LDAP <zulalila@apache.org>",
        ),
        (lambda _fake: None, "Zula Purdy <zulalila@apache.org>"),
        (lambda fake: fake.add("zulalila", "", "zulalila@example.org"), "Zula Purdy <zulalila@apache.org>"),
        (_unanswered("the directory has not read LDAP yet"), "Zula Purdy <zulalila@apache.org>"),
        (_unanswered("the directory answered 503"), "Zula Purdy <zulalila@apache.org>"),
        (_refusing, "Zula Purdy <zulalila@apache.org>"),
    ],
    ids=["named", "unknown", "unnamed", "not-read", "unavailable", "refused"],
)
async def test_the_member_signs_with_the_name_the_directory_has_or_the_one_committee_info_writes(
    authenticated_client, sent, monkeypatch, directory_fake, holding: Callable[[DirectoryFake], None], signed
) -> None:
    """The directory's name for the member before the one committee-info writes them with ("Zula Purdy"), which
    signs where the directory names nobody, or cannot be asked - by then it has said that nobody has the
    address, so the draft is made."""
    chair = await _chair(authenticated_client)
    asked = directory.find

    async def find(uid: str) -> directory.Person | None:
        holding(directory_fake)
        return await asked(uid)

    monkeypatch.setattr(directory, "find", find)

    drafted = await chair.post("/api/roster/record/boyau/invitations/draft", json=CANDIDATE)

    assert drafted.status_code == 200, await drafted.get_data(as_text=True)
    assert (await drafted.get_json())["from"] == signed


@pytest.mark.parametrize(
    ("uid", "signed"),
    [("dle", "Đồng Lễ"), ("stacy75", "stacy75")],
    ids=["written", "nowhere"],
)
async def test_without_an_account_the_secretary_signs_with_the_name_committee_info_writes_or_the_uid(
    authenticated_client, sent, uid, signed
) -> None:
    """The directory knows nobody here. dle is the Secretary as committee-info writes them; stacy75
    is a member committee-info never writes, and signs with the uid. The header encodes a name that is not
    ASCII, as `formataddr` does."""
    secretary = await authenticated_client(uid, roles="secretary")

    drafted = await secretary.post("/api/roster/record/boyau/invitations/draft", json=CANDIDATE)

    assert drafted.status_code == 200, await drafted.get_data(as_text=True)
    assert (await drafted.get_json())["from"] == formataddr((signed, f"{uid}@apache.org"))


async def test_an_invitation_drafted_for_a_pmc_whose_site_is_on_www_copies_no_list(authenticated_client, sent) -> None:
    """www.apache.org is the Foundation's site, and a PMC whose site is a page on it has no private list."""
    chair = await _chair(authenticated_client)
    assert (await chair.get("/api/roster/record/boyau/invitations")).status_code == 200, "the read seeds the roster"
    async with store.LOCK:
        roster = await store.load()
        roster.bodies["boyau"].site = "https://www.apache.org/boyau/"
        await store.save(roster, [store.Change("boyau", "site on www")], store.Provenance("api"))

    drafted = await chair.post("/api/roster/record/boyau/invitations/draft", json=CANDIDATE)

    assert drafted.status_code == 200, await drafted.get_data(as_text=True)
    assert (await drafted.get_json())["cc"] is None


async def test_with_no_mail_server_the_invitation_is_kept_for_the_member_to_send(
    authenticated_client, monkeypatch
) -> None:
    async def never(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("sent")

    monkeypatch.setattr(mail, "deliver", never)
    chair = await _chair(authenticated_client)

    invited = await (await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).get_json()

    assert invited["mailed"] is False
    assert invited["text"].startswith("Dear Jane Doe,")


async def test_a_mail_server_that_refuses_it_keeps_nothing(authenticated_client, monkeypatch) -> None:
    async def refuse(*_args: Any, **_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(mail, "deliver", refuse)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    chair = await _chair(authenticated_client)

    refused = await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)

    assert refused.status_code == 503
    assert await (await chair.get("/api/roster/record/boyau/invitations")).get_json() == []


async def test_who_may_invite_and_what_is_refused(authenticated_client, sent, directory_fake) -> None:
    """Somebody with an account is added, not invited; nobody is invited to one PMC twice at once. jorn has an
    account, and is no member of Boyau's PMC."""
    chair = await _chair(authenticated_client)
    outsider = await authenticated_client("jorn")
    directory_fake.add("janed", "Jane D", "jane@example.net")

    assert (await outsider.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).status_code == 403
    assert (await outsider.get("/api/roster/record/boyau/invitations")).status_code == 403
    admin = await authenticated_client("kurt", roles="admin")
    assert (await admin.get("/api/roster/record/boyau/invitations")).status_code == 403, "an admin reads no address"
    assert (await admin.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).status_code == 403
    assert (await (await admin.get("/api/roster/record/boyau/may")).get_json())["invite"] is False
    assert (await (await chair.get("/api/roster/record/boyau/may")).get_json())["invite"] is True
    assert (await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).status_code == 200
    again = await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE | {"email": "JANE@example.org"})
    has_account = await chair.post(
        "/api/roster/record/boyau/invitations", json=CANDIDATE | {"email": "jane@example.net"}
    )
    no_address = await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE | {"email": "jane"})
    fresh = CANDIDATE | {"email": "fresh@example.org"}
    not_a_link = await chair.post("/api/roster/record/boyau/invitations", json=fresh | {"vote": "the vote"})
    two_lines = await chair.post("/api/roster/record/boyau/invitations", json=fresh | {"name": "Jane\nBcc: x@y.z"})
    two_addresses = await chair.post("/api/roster/record/boyau/invitations", json=fresh | {"email": "evil,j@x.org"})

    assert [r.status_code for r in (again, has_account, no_address, not_a_link, two_lines, two_addresses)] == [409] * 6
    assert "the vote link is not a web address" in await not_a_link.get_data(as_text=True)
    assert "on one line" in await two_lines.get_data(as_text=True)
    assert "not one address" in await two_addresses.get_data(as_text=True)
    assert "janed, who has an account" in await has_account.get_data(as_text=True)
    assert len(sent) == 1


async def test_of_two_accounts_that_share_the_address_the_refusal_names_the_first_by_uid(
    authenticated_client, monkeypatch
) -> None:
    """Neither the order the directory gives the accounts in nor their names decide which one the refusal names."""
    chair = await _chair(authenticated_client)
    shared = ["jane@example.net"]
    in_its_order = [
        {"uid": "zjane", "name": "Jane A", "mail": shared},
        {"uid": "janed", "name": "Jane D", "mail": shared},
    ]

    async with answering({"/api/directory/people": (200, in_its_order)}) as url:
        monkeypatch.setattr(config.get().directory, "url", url)
        refused = await chair.post("/api/roster/record/boyau/invitations/draft", json=CANDIDATE | {"email": shared[0]})

    assert refused.status_code == 409
    assert "jane@example.net is the address of janed," in await refused.get_data(as_text=True)


@pytest.mark.parametrize("route", ["invitations/draft", "invitations"])
@pytest.mark.parametrize("cause", ["not-read", "nothing-answers"])
async def test_where_the_directory_cannot_be_asked_nobody_is_invited(
    authenticated_client, sent, monkeypatch, directory_fake, route, cause
) -> None:
    """Not drafted as if nobody had the address: somebody with an account is added, not invited, and only the
    directory can say who has one. Whether it has not read LDAP yet or does not answer over HTTP."""
    chair = await _chair(authenticated_client)
    if cause == "not-read":
        directory_fake.not_read()
    else:
        monkeypatch.setattr(config.get().directory, "url", nowhere())

    refused = await chair.post(f"/api/roster/record/boyau/{route}", json=CANDIDATE)

    assert refused.status_code == 503, await refused.get_data(as_text=True)
    assert "the directory cannot be asked now: try again" in await refused.get_data(as_text=True)
    assert (sent, await (await chair.get("/api/roster/record/boyau/invitations")).get_json()) == ([], [])


async def test_only_the_directory_not_answering_is_said_to_be_the_directory_s(
    authenticated_client, sent, monkeypatch
) -> None:
    """Anything else in the draft that does not answer is not the directory, and the 503 that names the directory
    is not answered for it: the 503 of any service that does not answer is (`app.api`)."""

    async def unanswered(_body: Any, _email: str) -> None:
        raise service_http.UnavailableError("something else did not answer")

    monkeypatch.setattr(invitations, "_refuse_a_second", unanswered)
    chair = await _chair(authenticated_client)

    refused = await chair.post("/api/roster/record/boyau/invitations/draft", json=CANDIDATE)

    text = await refused.get_data(as_text=True)
    assert "the directory cannot be asked" not in text
    assert (refused.status_code, text) == (503, "a service the roster asks cannot answer just now: try again")


@pytest.mark.parametrize("route", ["invitations/draft", "invitations"])
async def test_a_directory_that_refuses_is_not_said_to_be_one_that_cannot_be_asked(
    authenticated_client, sent, monkeypatch, caplog, route
) -> None:
    """A 403 from the directory - a JWT it cannot check - is a deployment error: 503 that says the directory refuses,
    and not "try again", nor a bare 500. Nothing is drafted or sent as if nobody had the address."""

    async def refused() -> dict[str, directory.Person]:
        raise service_http.RefusedError(403, "not signed in")

    monkeypatch.setattr(directory, "known", refused)
    chair = await _chair(authenticated_client)

    with caplog.at_level(logging.ERROR, logger="app.roster.api.invitations"):
        response = await chair.post(f"/api/roster/record/boyau/{route}", json=CANDIDATE)

    said = await response.get_data(as_text=True)
    assert response.status_code == 503
    assert "the directory refuses the roster, and cannot say whether the address has an account" in said
    assert "the directory cannot be asked" not in said
    assert "try again" not in said
    assert sent == []
    # the deployment's error, which only the log tells: BAT's client reads any 5xx as a service that does not answer
    logged = [r.getMessage() for r in caplog.records if r.name == "app.roster.api.invitations"]
    assert logged == ["roster: the directory refuses to say whether an address has an account: not signed in"]


async def test_an_invitation_is_withdrawn_once_and_only_from_its_own_pmc(authenticated_client, sent) -> None:
    chair = await _chair(authenticated_client)
    invited = await (await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).get_json()
    secretary = await authenticated_client("dle", roles="secretary")

    elsewhere = await secretary.post(f"/api/roster/record/arbustum/invitations/{invited['id']}/withdraw")
    withdrawn = await chair.post(f"/api/roster/record/boyau/invitations/{invited['id']}/withdraw")
    again = await chair.post(f"/api/roster/record/boyau/invitations/{invited['id']}/withdraw")

    assert (elsewhere.status_code, withdrawn.status_code, again.status_code) == (404, 200, 409)
    assert [(await withdrawn.get_json())[key] for key in ("state", "name", "email")] == ["withdrawn", None, None]


def _event(name: str, **data: Any) -> dict[str, Any]:
    event = json.loads((EXAMPLES / f"{name}.json").read_text())
    event["data"] |= data
    return event


async def test_the_events_move_an_invitation_on(authenticated_client, sent) -> None:
    """The ICLA filed answers the invitation by its address; the account made, by the uid asked for."""
    chair = await _chair(authenticated_client)
    invited = await (await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).get_json()
    icla = _event("icla-filed", email="Jane@Example.org", project="boyau")
    del icla["data"]["invitation"]

    filed = await invitations.on_event(icla)
    [accepted] = await (await chair.get("/api/roster/record/boyau/invitations")).get_json()
    again = await invitations.on_event(icla)
    withdrawn = await chair.post(f"/api/roster/record/boyau/invitations/{invited['id']}/withdraw")
    created = await invitations.on_event(_event("account-created", uid="janedoe"))
    refused = await invitations.on_event(_event("account-created") | {"source": "whimsy"})

    assert (filed, created) == (f"{invited['id']}: ICLA filed", f"{invited['id']}: account created")
    assert (accepted["name"], accepted["email"]) == (None, None), "erased once the ICLA accepted it"
    assert again == "no invitation waits for this ICLA", "delivered twice, it moves nothing"
    assert withdrawn.status_code == 409, "accepted, it is not withdrawn"
    assert refused.startswith("refused: ")
    [listed] = await (await chair.get("/api/roster/record/boyau/invitations")).get_json()
    assert (listed["state"], listed["uid"]) == ("account-created", "janedoe")
    assert (listed["name"], listed["email"]) == (None, None), "erased once the ICLA accepted it"


async def test_a_relay_that_refuses_the_candidate_keeps_nothing_and_names_nobody(
    authenticated_client, monkeypatch
) -> None:
    """Taken only for the private list, the PMC would be told of a mail nobody received; a relay that
    raises says why in words that may hold the address."""
    import aiosmtplib

    async def refuse_jane(_email: Any, **_kwargs: Any) -> Any:
        return {"jane@example.org": (550, "no such user")}, "250 ok"

    async def raise_jane(_email: Any, **_kwargs: Any) -> Any:
        raise aiosmtplib.SMTPRecipientsRefused([aiosmtplib.SMTPRecipientRefused(550, "no", "jane@example.org")])

    monkeypatch.setattr(config.get(), "smtp", config.SMTPConfig(host="relay.example.invalid", port=2525))
    chair = await _chair(authenticated_client)
    answers = []
    for relay in (refuse_jane, raise_jane):
        monkeypatch.setattr(mail.aiosmtplib, "send", relay)
        answers.append(await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE))

    assert [answer.status_code for answer in answers] == [503, 503]
    said = [await answer.get_data(as_text=True) for answer in answers]
    assert all("jane@example.org" not in text for text in said), said
    assert await (await chair.get("/api/roster/record/boyau/invitations")).get_json() == []


async def test_a_relay_that_refuses_only_the_private_list_has_sent_it(authenticated_client, monkeypatch) -> None:
    async def refuse_the_list(_email: Any, **_kwargs: Any) -> Any:
        return {"private@boyau.apache.org": (550, "no such list")}, "250 ok"

    monkeypatch.setattr(config.get(), "smtp", config.SMTPConfig(host="relay.example.invalid", port=2525))
    monkeypatch.setattr(mail.aiosmtplib, "send", refuse_the_list)
    chair = await _chair(authenticated_client)

    invited = await (await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)).get_json()

    assert invited["mailed"] is True


async def test_two_members_inviting_one_candidate_at_once_send_one_invitation(
    authenticated_client, monkeypatch
) -> None:
    import asyncio

    sent: list[Any] = []

    async def slow(email: Any) -> frozenset[str]:
        await asyncio.sleep(0.2)
        sent.append(email)
        return frozenset()

    monkeypatch.setattr(mail, "deliver", slow)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    chair = await _chair(authenticated_client)

    answers = await asyncio.gather(
        chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE),
        chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE),
    )

    assert sorted(answer.status_code for answer in answers) == [200, 409]
    assert len(sent) == 1


async def test_an_icla_moves_only_the_invitation_to_the_pmc_it_names(authenticated_client, sent) -> None:
    chair = await _chair(authenticated_client)
    secretary = await authenticated_client("dle", roles="secretary")
    await chair.post("/api/roster/record/boyau/invitations", json=CANDIDATE)
    await secretary.post("/api/roster/record/arbustum/invitations", json=CANDIDATE)
    icla = _event("icla-filed", email="jane@example.org", project="boyau")
    del icla["data"]["invitation"]

    await invitations.on_event(icla)

    [boyau] = await (await chair.get("/api/roster/record/boyau/invitations")).get_json()
    [arbustum] = await (await secretary.get("/api/roster/record/arbustum/invitations")).get_json()
    assert (boyau["state"], arbustum["state"]) == ("icla-filed", "invited")
    assert arbustum["name"] == "Jane Doe", "another PMC's invitation keeps its candidate"


async def test_an_event_is_refused_where_its_source_or_its_data_is_not_its_types(app) -> None:
    created = _event("account-created")
    wrong_source = created | {"source": "roster"}
    wrong_data = _event("icla-filed") | {"dataschema": created["dataschema"], "data": created["data"]}

    assert (await invitations.on_event(wrong_source)).startswith("refused: ")
    assert (await invitations.on_event(wrong_data)).startswith("refused: ")
