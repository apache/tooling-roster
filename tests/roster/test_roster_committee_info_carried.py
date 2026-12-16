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

"""committee-info in the shapes production's round trip did not carry, read into the record and rendered back.

The fixture holds one of each: a section 3 block another writer laid out in columns of its own, with
names that are not ASCII; `:mail` and `:diary` in the yaml; establishment headings written as free
text; a yaml `:name` that is not the one section 1 lists; and five committees whose section 3 block
is headed with a month their yaml entry does not have. The bodies are invented, the shapes are not.
"""

from __future__ import annotations

import datetime
import io
import json
import pathlib
import shutil
from typing import TYPE_CHECKING

import jsonschema
import pytest

from app import config
from app import mail as mail_module
from app.committee_info_file.parser import CommitteeInfoParser
from app.committee_info_file.sections import CommitteeMember, MemberColumns, member_leads
from app.committee_info_file.serializer import CommitteeInfoSerializer
from app.roster import committee_info, files, invitations, notices, rendering, store
from app.roster import roles as roster_roles
from app.roster.layout import Person
from app.roster.record import Body, Kind, Membership, private_list
from app.roster.tables import Invitation, RosterChange
from tests.fakes import roles

if TYPE_CHECKING:
    from email.message import EmailMessage

FIXTURE = pathlib.Path(__file__).parents[1] / "data" / "committee-info-carried"
TXT = FIXTURE / "committee-info.txt"
YAML = FIXTURE / "committee-info.yaml"
SCHEMA = pathlib.Path(__file__).parents[2] / "schema"

ESTABLISHED: dict[str, tuple[str, str]] = {
    "brand": (
        "    :description: Define how Apache projects should refer to trademarks and display their brand\n",
        "2009-11",
    ),
    "comdev": ("    :description: Resources to help people become involved with Apache projects\n", "2009-11"),
    "dataprivacy": ("    :description: Managing the ASF's data privacy strategy\n", "2021-06"),
    "diversity": (
        "    :description: Understanding and promoting the diversity and inclusion of our open source communites\n",
        "2019-05",
    ),
    "fundraising": ("    :description: Fund Raising\n", "2009-11"),
    "tooling": ("    :name: Tooling\n", "2026-06"),
    "legal": ("    :description: Establishing and managing legal policies\n", "2007-03"),
}
"""The committees whose section 3 block is headed with the month they were established and whose yaml
entry says nothing of it: the line each entry ends with, and the month the record adds after it. Diversity's
and Tooling's headings write the month in one digit ("est. 5/2019")."""

ADDED = [
    "will add :established 2009-11 for brand, comdev, fundraising",
    "will add :established 2021-06 for dataprivacy",
    "will add :established 2019-05 for diversity",
    "will add :established 2026-06 for tooling",
    "will add :established 2007-03 for legal",
]

GALLET = "gallet: established written as 'est. 06/2022', the record says '2013-11'"
"""A heading that is a plain date the yaml contradicts: re-established in 2022, by the yaml in 2013."""


async def _read():
    parser = CommitteeInfoParser(TXT)
    return committee_info.read(await parser.parse_txt(), await parser.parse_yaml(), YAML.read_text(encoding="utf-8"))


def _with_established() -> str:
    text = YAML.read_text(encoding="utf-8")
    for last, month in ESTABLISHED.values():
        assert text.count(last) == 1, last
        text = text.replace(last, f"{last}    :established: {month}\n")
    return text


def _block(text: str, name: str) -> str:
    start = text.index(f"* {name}  (")
    return text[start : text.index("\n\n", start)]


# --- the round trip -----------------------------------------------------------------------------


async def test_the_status_check_comes_back_byte_for_byte_and_says_what_it_will_add(
    running_app, working_copy: pathlib.Path
) -> None:
    """What the server status page reads: no file differs, the one heading the yaml contradicts is named, and
    each `:established` the record writes is said with its value, apart from the files."""
    shutil.copy(TXT, working_copy / "committers" / "board" / TXT.name)
    shutil.copy(YAML, working_copy / "committers" / "board" / YAML.name)

    async with running_app.app_context():
        drift = await files.round_trip()

    assert drift.differences == {}, "\n".join(line for lines in drift.differences.values() for line in lines)
    assert drift.gaps == [GALLET]
    assert drift.additions == ADDED


async def test_a_block_in_columns_of_its_own_comes_back_in_them() -> None:
    bodies, layout = await _read()

    assert _block(rendering.render_txt(bodies, layout), "Carrack") == _block(TXT.read_text(encoding="utf-8"), "Carrack")
    assert rendering.render_txt(bodies, layout) == TXT.read_text(encoding="utf-8")


async def test_the_apply_writes_a_block_back_in_its_own_columns() -> None:
    """BAT's apply serializes the whole file it parsed: a block it was not asked to touch keeps its columns."""
    output = io.StringIO()
    CommitteeInfoSerializer(await CommitteeInfoParser(TXT).parse_txt()).serialize(output)

    assert _block(output.getvalue(), "Carrack") == _block(TXT.read_text(encoding="utf-8"), "Carrack")


async def test_the_yaml_comes_back_with_the_establishments_and_nothing_else() -> None:
    bodies, layout = await _read()

    assert rendering.render_yaml(bodies, layout) == _with_established()
    assert rendering.render_yaml(bodies, layout, with_additions=False) == YAML.read_text(encoding="utf-8")
    assert rendering.additions(bodies, layout) == {
        (":established", "2009-11"): ["brand", "comdev", "fundraising"],
        (":established", "2021-06"): ["dataprivacy"],
        (":established", "2019-05"): ["diversity"],
        (":established", "2026-06"): ["tooling"],
        (":established", "2007-03"): ["legal"],
    }


async def test_what_the_files_carry_and_the_record_does_not_model_is_no_gap() -> None:
    """`:diary`, a heading in words of its own and a yaml name of its own are the layout's to carry; `:mail`
    is the record's. A heading that is a plain date is a fact, and Gallet's is not the yaml's."""
    bodies, layout = await _read()

    gaps = committee_info.gaps(bodies, layout)
    assert gaps == [GALLET], "\n".join(gaps)


async def test_a_heading_with_the_month_in_one_digit_is_read_and_written_back_as_it_was() -> None:
    bodies, layout = await _read()

    assert (bodies["diversity"].established, bodies["tooling"].established) == ("2019-05", "2026-06")
    assert _block(rendering.render_txt(bodies, layout), "Diversity and Inclusion").startswith(
        "* Diversity and Inclusion  (est. 5/2019)\n"
    )


async def test_a_plain_heading_the_yaml_contradicts_is_named() -> None:
    parser = CommitteeInfoParser(TXT)
    ci_yaml = await parser.parse_yaml()
    ci_yaml.data[":tlps"]["carrack"][":established"] = "2007-09"
    bodies, layout = committee_info.read(await parser.parse_txt(), ci_yaml)

    assert "carrack: established written as 'est. 05/2007', the record says '2007-09'" in committee_info.gaps(
        bodies, layout
    )


async def test_a_record_that_lost_its_establishment_is_named() -> None:
    bodies, layout = await _read()
    bodies["arbustum"].established = None

    assert "arbustum: established written as 'est. 01/2002', the record says None" in committee_info.gaps(
        bodies, layout
    )


async def test_a_record_without_the_mail_renders_the_yaml_without_it() -> None:
    """Rendered from the record, not carried: a record that lost it does not come back byte for byte."""
    bodies, layout = await _read()
    bodies["rosmarine"].mail = None

    rosmarine = rendering.render_yaml(bodies, layout).split("  rosmarine:\n")[1].split("  rugine:\n")[0]
    assert rosmarine == "    :name: RosMarine\n    :site: https://rosmarine.apache.org/\n    :established: 2011-02\n"


# --- a block that grows -------------------------------------------------------------------------


async def test_a_block_widens_for_a_longer_name_as_its_writer_would() -> None:
    bodies, layout = await _read()
    bodies["carrack"].pmc.append(Membership(uid="raheem", joined="2026-11-10"))
    people = {"raheem": Person(uid="raheem", name="Raheem Runolfsdottir-Ålund", email="raheem@apache.org")}

    assert _block(rendering.render_txt(bodies, layout, people), "Carrack") == (
        "* Carrack  (est. 05/2007)\n"
        "    Raheem Runolfsdottir-Ålund <raheem@apache.org> [2026-11-10]\n"
        "    Αγαθάγγελος Κεδίκογλου     <ked@apache.org>    [2007-05-16]\n"
        "    Štěpán Florián             <stepan@apache.org> [2007-05-16]\n"
        "    Roland Åberg               <raberg@apache.org> [2026-10-14]\n"
        "    Đồng Lễ                    <dle@apache.org>    [2026-10-14]"
    )


async def test_a_block_in_the_files_own_columns_widens_by_its_rule() -> None:
    """Every other block is written the way BAT has always written them, and grows that way."""
    bodies, layout = await _read()
    bodies["arbustum"].pmc.append(Membership(uid="raheem", joined="2026-11-10"))
    people = {"raheem": Person(uid="raheem", name="Raheem Runolfsdottir-Ålund", email="raheem@apache.org")}

    assert _block(rendering.render_txt(bodies, layout, people), "Arbustum") == (
        "* Arbustum  (est. 01/2002)\n"
        "    Brian Torphic               <bt@apache.org>                  [2001-01-01]\n"
        "    Raheem Runolfsdottir-Ålund  <raheem@apache.org>              [2026-11-10]"
    )


# --- :mail is the record's ----------------------------------------------------------------------


async def test_mail_is_read_into_the_record_as_written_and_rendered_from_it() -> None:
    bodies, layout = await _read()

    assert {body_id: body.mail for body_id, body in bodies.items() if body.mail} == {
        "brand": "trademarks@apache.org",
        "comdev": "community.apache.org",
        "concom": "planners@apachecon.org",
        "dataprivacy": "privacy@apache.org",
        "fundraising": "fundraising-private@apache.org",
        "infrastructure": "infra.apache.org",
        "legal": "legal-private@apache.org",
        "w3crelations": "w3c.apache.org",
        "gallet": "gallet-private@apache.org",
        "rosmarine": "rm.apache.org",
        "rugine": "rugine-private@apache.org",
    }
    bodies["rosmarine"].mail = "rosmarine.apache.org"
    assert "  rosmarine:\n    :name: RosMarine\n    :mail: rosmarine.apache.org\n" in rendering.render_yaml(
        bodies, layout
    )


async def test_a_body_with_mail_is_1_3_and_newer_than_1_2() -> None:
    bodies, _ = await _read()
    document = bodies["rosmarine"].document()

    def valid(name: str) -> bool:
        return jsonschema.Draft202012Validator(json.loads((SCHEMA / name).read_text())).is_valid(document)

    assert document["mail"] == "rm.apache.org"
    assert document["schema"] == {"major": 1, "minor": 4}
    assert valid("roster-1.3.json")
    assert valid("roster-1.json")
    assert not valid("roster-1.2.json"), "1.2 does not know mail"


@pytest.mark.parametrize(
    ("body_id", "address"),
    [
        # an address is the private list
        ("brand", "trademarks@apache.org"),
        ("legal", "legal-private@apache.org"),
        ("gallet", "gallet-private@apache.org"),
        # a mail domain has it as private@, whatever the body's kind
        ("comdev", "private@community.apache.org"),
        ("rosmarine", "private@rm.apache.org"),
        ("infrastructure", "private@infra.apache.org"),
        # no mail: from the site, as before
        ("carrack", "private@carrack.apache.org"),
    ],
)
async def test_the_private_list_is_where_the_record_says_mail_goes(body_id: str, address: str) -> None:
    """committee-info.yaml writes `:mail` as an address or as the mail domain a body's lists are on."""
    bodies, _ = await _read()
    body = bodies[body_id]

    assert private_list(body.id, body.kind, body.site, body.mail) == address


@pytest.mark.parametrize(
    "mail",
    [
        " ",
        "a@b@c",
        "@apache.org",
        "private@",
        "mailto:private@rm.apache.org",
        "https://rm.apache.org/",
        "rm.apache.org.",
    ],
)
async def test_a_mail_that_is_neither_an_address_nor_a_host_is_carried_and_named(mail: str) -> None:
    parser = CommitteeInfoParser(TXT)
    ci_yaml = await parser.parse_yaml()
    ci_yaml.data[":tlps"]["rosmarine"][":mail"] = mail
    bodies, layout = committee_info.read(await parser.parse_txt(), ci_yaml)

    assert bodies["rosmarine"].mail is None, "no list is derived from it"
    assert f"rosmarine: yaml :mail is {mail!r}, the record says None" in committee_info.gaps(bodies, layout)
    assert rendering.render_yaml_data(bodies, layout)[":tlps"]["rosmarine"][":mail"] == mail, "carried as written"


@pytest.mark.parametrize(
    ("mail", "address"),
    [("Private@RM.Apache.org", "Private@rm.apache.org"), ("RM.Apache.ORG", "private@rm.apache.org")],
)
async def test_a_mail_in_upper_case_is_kept_as_written_and_its_host_read_in_lower(mail: str, address: str) -> None:
    parser = CommitteeInfoParser(TXT)
    ci_yaml = await parser.parse_yaml()
    ci_yaml.data[":tlps"]["rosmarine"][":mail"] = mail
    bodies, _ = committee_info.read(await parser.parse_txt(), ci_yaml)
    rosmarine = bodies["rosmarine"]

    assert rosmarine.mail == mail
    assert private_list(rosmarine.id, rosmarine.kind, rosmarine.site, rosmarine.mail) == address


async def test_a_yaml_value_the_record_reads_otherwise_is_named() -> None:
    """Not only `:name`'s: a listed PMC the yaml calls retired is current, and the yaml says otherwise."""
    parser = CommitteeInfoParser(TXT)
    ci_yaml = await parser.parse_yaml()
    ci_yaml.data[":tlps"]["carrack"][":retired"] = "2026-10"
    bodies, layout = committee_info.read(await parser.parse_txt(), ci_yaml)

    assert "carrack: yaml :retired is '2026-10', the record says None" in committee_info.gaps(bodies, layout)


# --- each place a body's private list is mailed or shown ------------------------------------------

# a PMC whose recorded mail is not the list its site would name
BOYAU = Body(
    id="boyau",
    kind=Kind.PMC,
    name="Boyau",
    chair="zulalila",
    site="https://boyau.apache.org/",
    mail="boyau-private@apache.org",
    pmc=[Membership(uid="zulalila")],
)


@pytest.fixture
def sent(monkeypatch) -> list[EmailMessage]:
    mailed: list[EmailMessage] = []

    async def deliver(email: EmailMessage) -> frozenset[str]:
        mailed.append(email)
        return frozenset()

    monkeypatch.setattr(mail_module, "deliver", deliver)
    monkeypatch.setattr(config.get().base, "dev_mode", True)
    return mailed


async def test_a_notice_goes_to_the_recorded_mail(app) -> None:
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

    notice = await notices.notice_of(change, BOYAU)
    assert notice is not None and notice.to == "boyau-private@apache.org"


async def test_an_invitation_copies_the_recorded_mail(running_app, sent) -> None:
    invitation = Invitation(
        id="inv-mail", body_id="boyau", name="Jane Doe", email="jane@example.org", pmc=True, by="zulalila"
    )

    async with running_app.app_context():
        await invitations.invite(invitation, BOYAU, "Zula Purdy")

    assert [email["Cc"] for email in sent] == ["boyau-private@apache.org"]


async def test_a_drafted_invitation_and_may_name_the_recorded_mail(
    authenticated_client, board_records_fake, directory_fake, monkeypatch, sent
) -> None:
    """zulalila chairs Boyau, and is somebody the roster knows. The directory answers, for the invitation's draft."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().directory, "url", directory_fake.url)
    roles.holding(monkeypatch, known=["zulalila"])

    async def held() -> None:
        pass

    monkeypatch.setattr(roster_roles, "refresh", held)
    chair = await authenticated_client("zulalila")
    assert (await chair.get("/api/roster/record/boyau/invitations")).status_code == 200, "the read seeds the roster"
    async with store.LOCK:
        roster = await store.load()
        roster.bodies["boyau"].mail = "boyau-private@apache.org"
        await store.save(roster, [store.Change("boyau", "mail")], store.Provenance("api"))

    drafted = await chair.post(
        "/api/roster/record/boyau/invitations/draft",
        json={
            "name": "Jane Doe",
            "email": "jane@example.org",
            "pmc": True,
            "vote": "https://lists.apache.org/thread/x",
        },
    )
    may = await chair.get("/api/roster/record/boyau/may")

    assert drafted.status_code == 200, await drafted.get_data(as_text=True)
    assert (await drafted.get_json())["cc"] == "boyau-private@apache.org"
    assert (await may.get_json())["private_list"] == "boyau-private@apache.org"


# --- the columns of a block ---------------------------------------------------------------------


def _members(*rows: tuple[str, str]) -> list[CommitteeMember]:
    return [CommitteeMember(name=name, email=email, added="2026-11-10") for name, email in rows]


async def test_a_block_keeps_its_columns_when_its_widest_member_leaves() -> None:
    bodies, layout = await _read()
    bodies["carrack"].pmc = [m for m in bodies["carrack"].pmc if m.uid != "ked"]

    assert _block(rendering.render_txt(bodies, layout), "Carrack") == (
        "* Carrack  (est. 05/2007)\n"
        "    Štěpán Florián         <stepan@apache.org> [2007-05-16]\n"
        "    Roland Åberg           <raberg@apache.org> [2026-10-14]\n"
        "    Đồng Lễ                <dle@apache.org>    [2026-10-14]"
    )


def test_rows_separated_by_a_tab_are_in_no_columns_of_spaces() -> None:
    """Aligned, but the columns would write spaces where the file has a tab: not the block's columns."""
    members = _members(("Ann Lee", "ann@apache.org"), ("Bo Ek", "bo@apache.org"))
    leads = ["Ann Lee <ann@apache.org>\t", "Bo Ek   <bo@apache.org> \t"]

    assert MemberColumns.of(members, leads) is None


def test_a_block_with_a_wider_gap_after_the_address_keeps_it_when_the_column_widens() -> None:
    members = _members(("Ann Lee", "ann@apache.org"), ("Bo Ek", "bo@apache.org"))
    leads = ["Ann Lee <ann@apache.org>   ", "Bo Ek   <bo@apache.org>    "]
    columns = MemberColumns.of(members, leads)

    grown = [*members, *_members(("Cy", "cyrille.long@apache.org"))]
    assert member_leads(grown, columns) == [
        "Ann Lee <ann@apache.org>            ",
        "Bo Ek   <bo@apache.org>             ",
        "Cy      <cyrille.long@apache.org>   ",
    ]


# --- the status page ----------------------------------------------------------------------------


async def test_the_status_says_the_additions_apart(
    running_app, authenticated_client, board_records_fake, monkeypatch
) -> None:
    """What BAT's server status page shows of the round trip, as the roster's status answers it."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(
        files._STATUS,
        "last",
        files.Drift(
            checked_at=datetime.datetime(2026, 11, 10, tzinfo=datetime.UTC),
            differences={},
            additions=["will add :established 2009-11 for brand, comdev"],
        ),
    )

    admin = await authenticated_client("halldor", roles="admin")

    response = await admin.get("/api/roster/status")

    assert response.status_code == 200, await response.get_data(as_text=True)
    drift = (await response.get_json())["drift"]
    assert (drift["differences"], drift["additions"]) == ({}, ["will add :established 2009-11 for brand, comdev"])


async def test_a_yaml_key_the_record_neither_holds_nor_carries_is_still_named() -> None:
    parser = CommitteeInfoParser(TXT)
    ci_yaml = await parser.parse_yaml()
    ci_yaml.data[":tlps"]["gallet"][":logo"] = "gallet.svg"
    bodies, layout = committee_info.read(await parser.parse_txt(), ci_yaml)

    assert committee_info.gaps(bodies, layout) == [GALLET, "gallet: yaml key :logo is not in the record"]


@pytest.mark.parametrize(
    ("kind", "site", "mail", "address"),
    [
        # the recorded mail first, where the site would name no list or another one
        (Kind.PMC, "https://www.apache.org/boyau/", "boyau.apache.org", "private@boyau.apache.org"),
        (Kind.PMC, "https://boyau.apache.org/", "boyau-private@apache.org", "boyau-private@apache.org"),
        # then a PMC's site, never www; then the few the Foundation runs elsewhere
        (Kind.PMC, "https://www.apache.org/boyau/", None, None),
        (Kind.PMC, "https://boyau.apache.org/", None, "private@boyau.apache.org"),
        (Kind.PRESIDENTS_COMMITTEE, "https://brand.apache.org/", None, "trademarks@apache.org"),
    ],
)
def test_the_recorded_mail_comes_before_the_site(kind: Kind, site: str, mail: str | None, address: str | None) -> None:
    body_id = "brand" if kind == Kind.PRESIDENTS_COMMITTEE else "boyau"

    assert private_list(body_id, kind, site, mail) == address
