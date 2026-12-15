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

"""What the roster answers BAT core with - `GET /api/roster/bodies` - and the names it writes for people the files
have not named. What BAT core makes of the answer is BAT's, and tested there.

Read from the fixture's committee-info, the way the roster reads the working copy until the flip.
"""

from __future__ import annotations

import pathlib
from typing import Any

import pytest

from app import config, slugs
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import bodies, committee_info, names, store, working_copy
from app.roster.committee_info import ReadingError
from tests.fakes import roles

FIXTURE = pathlib.Path(__file__).parents[1] / "data" / "wc" / "committers" / "board" / "committee-info.txt"


async def _read() -> tuple:
    parser = CommitteeInfoParser(FIXTURE)
    return await parser.parse_txt(), await parser.parse_yaml()


async def _current() -> bodies.Current:
    ci_txt, ci_yaml = await _read()
    found, layout = committee_info.read(ci_txt, ci_yaml)
    return bodies.current_in(found, layout, names.of_committee_info(ci_yaml))


async def test_every_body_section_1_lists_is_answered_in_its_order_under_the_name_it_lists() -> None:
    ci_txt, _ = await _read()
    document = (await _current()).document()

    listed = [summary.name for summary in ci_txt.committees.pmcs]
    answered = [body["listed_as"] for body in document["bodies"] if body["kind"] == "pmc"]
    assert answered == listed


async def test_a_body_carries_its_people_by_uid_and_the_files_names_beside_them() -> None:
    document = (await _current()).document()

    arbustum = next(body for body in document["bodies"] if body["id"] == "arbustum")
    assert arbustum["chair"] == "bt"
    assert "name" not in arbustum["pmc"][0], "a person is a uid in the record"
    assert document["written"]["bt"] == {"name": "Brian Torphic", "email": "bt@example.org"}


async def test_the_title_a_committees_chair_holds_is_the_yamls_name() -> None:
    document = (await _current()).document()

    security = next(body for body in document["bodies"] if body["id"] == "security")
    assert (security["listed_as"], security["title"]) == ("Security Team", "Security")


async def test_section_2_and_the_yamls_ids_are_passed_on_while_the_file_carries_them() -> None:
    ci_txt, _ = await _read()
    document = (await _current()).document()

    assert document["reporting"]["periods"] == ci_txt.reporting.reporting_period
    assert [entry["name"] for entry in document["reporting"]["next_month"]] == [
        entry.name for entry in ci_txt.reporting.next_month
    ]
    assert "arbustum" in document["reporting"]["yaml"]


async def test_files_the_reader_refuses_raise_and_the_record_answers_only_when_asked(app, monkeypatch) -> None:
    ci_txt, ci_yaml = await _read()
    found, layout = committee_info.read(ci_txt, ci_yaml)

    async def load_ci():
        raise ReadingError("two rows that are one body")

    async def load() -> store.Roster:
        return store.Roster(bodies=found, layout=layout)

    monkeypatch.setattr(working_copy, "get", lambda: type("Files", (), {"load_ci": staticmethod(load_ci)})())
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().roster, "of_record", False)

    with pytest.raises(ReadingError):
        await bodies.current()
    current = await bodies.current(recorded=True)
    assert [body.id for body, _ in current.listed] == [body.id for body, _ in (await _current()).listed]


async def test_with_no_record_to_fall_back_on_the_reading_error_stands(app, monkeypatch) -> None:
    async def load_ci():
        raise ReadingError("two rows that are one body")

    async def load() -> store.Roster:
        return store.Roster(bodies={}, layout=None)

    monkeypatch.setattr(working_copy, "get", lambda: type("Files", (), {"load_ci": staticmethod(load_ci)})())
    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().roster, "of_record", False)

    with pytest.raises(ReadingError):
        await bodies.current(recorded=True)


async def test_the_route_answers_the_document(authenticated_client, monkeypatch) -> None:
    roles.holding(monkeypatch, known=["dle"])
    client = await authenticated_client("dle")
    current = await _current()

    async def answer(*, recorded: bool = False) -> bodies.Current:
        return current

    monkeypatch.setattr(bodies, "current", answer)

    response = await client.get("/api/roster/bodies")

    assert response.status_code == 200
    assert await response.get_json() == current.document()


# --- what the adversarial pass found ------------------------------------------------------------


def _arbustum(document: dict) -> dict:
    return next(body for body in document["bodies"] if body["id"] == "arbustum")


async def test_a_yaml_entry_with_no_name_still_reports_monthly_where_section_2_is_silent() -> None:
    """The roster passes the yaml's id on for a body section 2 does not name, which BAT core reads as reporting
    monthly."""
    ci_txt, ci_yaml = await _read()
    ci_yaml.data[":tlps"]["arbustum"].pop(":name")
    for heading in ci_txt.reporting.reporting_period:
        ci_txt.reporting.reporting_period[heading] = [
            n for n in ci_txt.reporting.reporting_period[heading] if n != "Arbustum"
        ]
    found, layout = committee_info.read(ci_txt, ci_yaml)
    document = bodies.current_in(found, layout, names.of_committee_info(ci_yaml)).document()

    assert "arbustum" in document["reporting"]["yaml"]
    assert "title" not in _arbustum(document)


async def test_a_pmc_section_1_lists_exists_whatever_the_yaml_says_and_the_yaml_renders_as_written() -> None:
    from app.roster import rendering

    ci_txt, ci_yaml = await _read()
    ci_yaml.data[":tlps"]["arbustum"][":retired"] = "2026-10"
    found, layout = committee_info.read(ci_txt, ci_yaml)
    document = bodies.current_in(found, layout, names.of_committee_info(ci_yaml)).document()

    assert (_arbustum(document)["listed_as"], _arbustum(document)["kind"]) == ("Arbustum", "pmc")
    assert ":retired: 2026-10" in rendering.render_yaml(found, layout), "the yaml says what it said"


async def test_a_new_pmc_and_a_renamed_one_are_listed_in_name_order() -> None:
    from app.roster import rendering
    from app.roster.record import Body, Kind, Membership

    ci_txt, ci_yaml = await _read()
    found, layout = committee_info.read(ci_txt, ci_yaml)
    found["aardvark"] = Body(id="aardvark", kind=Kind.PMC, name="Aardvark", chair="bt", pmc=[Membership(uid="bt")])
    found["arbustum"].name = "Zymurgy"

    pmcs = [name for body, name in rendering.listed(found, layout) if body.kind == Kind.PMC]

    assert pmcs == sorted(pmcs)
    assert pmcs[0] == "Aardvark" and pmcs[-1] == "Zymurgy"


async def test_files_the_reader_refuses_are_a_503_and_the_record_only_when_asked(
    authenticated_client, monkeypatch
) -> None:
    roles.holding(monkeypatch, known=["dle"])
    client = await authenticated_client("dle")
    current = await _current()
    asked: list[bool] = []

    async def answer(*, recorded: bool = False) -> bodies.Current:
        asked.append(recorded)
        if not recorded:
            raise ReadingError("two rows that are one body")
        return current

    monkeypatch.setattr(bodies, "current", answer)

    assert (await client.get("/api/roster/bodies")).status_code == 503
    assert (await client.get("/api/roster/bodies?recorded=true")).status_code == 200
    assert asked == [False, True]


# --- a committee's mailing lists come with it -----------------------------------------------------

_LISTS = ("private_list", "dev_list", "list_subdomain")


async def test_a_committee_s_mailing_lists_come_with_it_as_the_record_names_them() -> None:
    from app.roster import record

    document = (await _current()).document()

    for body in document["bodies"]:
        listed = slugs.slugify_committee(body["listed_as"])
        private, dev = record.mail_lists(listed, body["kind"], body.get("site"), body.get("mail"))
        subdomain = record.list_subdomain(body["kind"], body.get("site"), body.get("mail"))
        assert (body.get("private_list"), body.get("dev_list"), body.get("list_subdomain")) == (
            private,
            dev,
            subdomain,
        ), body["id"]
    named = {body["id"]: {key: body[key] for key in _LISTS if key in body} for body in document["bodies"]}
    assert named["boyau"] == {
        "private_list": "private@boyau.apache.org",
        "dev_list": "dev@boyau.apache.org",
        "list_subdomain": "boyau",
    }
    assert named["dataprivacy"] == {"private_list": "privacy@apache.org"}, "absent means absent"


def test_a_committee_s_lists_are_named_by_the_slug_of_its_listed_name_as_bat_core_names_it() -> None:
    """BAT core keys a committee by the slug of the name section 1 lists it under, and the few lists the
    Foundation runs elsewhere are keyed so: the yaml may key the body otherwise."""
    from app.roster.record import Body, Kind

    marketing = Body(id="markpub", kind=Kind.PRESIDENTS_COMMITTEE, name="Marketing and Publicity", chair="bt")
    current = bodies.Current(
        listed=[(marketing, "Marketing and Publicity")], titles={}, written={}, periods={}, next_month=[], renamed=[]
    )
    document = current.document()

    listed = next(body for body in document["bodies"] if body["id"] == "markpub")
    assert listed["private_list"] == "markpub@apache.org"


def _layout_naming(**names: str) -> Any:
    """A layout whose files write each uid with the name given."""
    import types

    from app.roster.layout import Person

    people = {uid: Person(uid=uid, name=name, email=f"{uid}@example.org") for uid, name in names.items()}
    return types.SimpleNamespace(people=lambda: people)


def _pmc_of(*uids: str) -> dict[str, Any]:
    """One PMC, its first uid the chair, every uid on it."""
    from app.roster.record import Body, Kind, Membership

    members = [Membership(uid=uid, joined="2020-01-01") for uid in uids]
    return {"zephyr": Body(id="zephyr", kind=Kind.PMC, name="Zephyr", chair=uids[0], pmc=members)}


@pytest.fixture
def directory_says(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The directory's answers to `known`, one per ask - an exception raised as it is - and what was asked."""
    from app.directory import client as directory
    from app.roster import rendering

    answers: list[Any] = []

    async def known() -> Any:
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(directory, "known", known)
    monkeypatch.setattr(rendering, "_DIRECTORY_NAMES", {})
    return answers


def _accounts(**names: str | None) -> dict[str, Any]:
    from app.directory.client import Person

    return {uid: Person(uid=uid, name=name, mail=()) for uid, name in names.items()}


async def test_somebody_new_to_the_files_is_named_as_the_directory_names_them(directory_says) -> None:
    """A uid standing in for a name nobody gave is no name to write: the renderer writes the uid itself then."""
    from app.roster import rendering

    directory_says.append(_accounts(ada="Ada Lovelace", alan="alan", grace=None, bt="Brian"))

    named = await rendering.named(_pmc_of("bt", "ada", "alan", "grace"), _layout_naming(bt="Brian Torphic"))

    assert {uid: person.name for uid, person in named.items()} == {"ada": "Ada Lovelace"}
    assert named["ada"].email == "ada@apache.org", "the address the file writes for a new row"


async def test_where_the_files_write_everybody_the_directory_is_not_asked(directory_says) -> None:
    from app.roster import rendering

    assert await rendering.named(_pmc_of("bt"), _layout_naming(bt="Brian Torphic")) == {}
    assert directory_says == [], "nothing was asked"


@pytest.mark.parametrize("failure", ["unavailable", "refused"])
async def test_a_directory_that_cannot_answer_leaves_the_names_it_gave_last(directory_says, failure: str) -> None:
    from asfauthz.quart.service_http import RefusedError, UnavailableError

    from app.roster import rendering

    error = UnavailableError("LDAP not read yet") if failure == "unavailable" else RefusedError(401, "no")
    directory_says.extend([_accounts(ada="Ada Lovelace"), error])
    await rendering.named(_pmc_of("ada"), _layout_naming())

    named = await rendering.named(_pmc_of("ada"), _layout_naming())

    assert {uid: person.name for uid, person in named.items()} == {"ada": "Ada Lovelace"}


async def test_somebody_the_directory_never_named_is_not_written_by_their_uid(directory_says) -> None:
    """Written by their uid, they would be the uid in the files for good: the files' name is what stands then."""
    from asfauthz.quart.service_http import UnavailableError

    from app.roster import rendering

    directory_says.append(UnavailableError("LDAP not read yet"))

    with pytest.raises(rendering.UnnamedError, match="cannot name newbie"):
        await rendering.named(_pmc_of("newbie"), _layout_naming())
