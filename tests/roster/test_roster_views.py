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

"""What the roster gives BAT in place of the files: which bodies exist, and the podlings.

The claim worth holding is that a reader moved onto the roster reads what it read before. Section 1
of committee-info.txt is what says a body exists today, so `bodies.listed` has to be exactly its
tables while the files are of record - and, once the record is, exactly what the record would render
into them.
"""

from __future__ import annotations

import pathlib
import shutil
from xml.etree import ElementTree

import pytest

from app import aliases, config, slugs
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import bodies, committee_info, podlings, store
from app.roster import roles as roster_roles
from app.roster import working_copy as roster_files
from app.roster.podlings import Podling
from app.roster.record import Body, Kind
from tests.fakes import roles

FIXTURE = pathlib.Path(__file__).parents[1] / "data" / "wc" / "committers" / "board" / "committee-info.txt"


async def _tables() -> list[str]:
    """The names section 1 writes, table by table - read straight off the file, as the minutes pages
    read them before the roster did."""
    section = (await CommitteeInfoParser(FIXTURE).parse_txt()).committees
    return [
        entry.name
        for entry in (
            *section.pmcs,
            *section.board_committees,
            *section.president_committees,
            *section.executive_officers,
            *section.additional_officers,
        )
    ]


async def _record() -> store.Roster:
    """The fixture as the roster seeds its record from it."""
    parser = CommitteeInfoParser(FIXTURE)
    found, layout = committee_info.read(await parser.parse_txt(), await parser.parse_yaml())
    return store.Roster(bodies=found, layout=layout)


def _of_record(monkeypatch, stored: store.Roster | None) -> None:
    """The record of record, stored as `stored` - or nothing stored, where it is None."""

    async def load() -> store.Roster:
        if stored is None:
            raise AssertionError("the store is not read while the files are of record")
        return stored

    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(roster_files, "get", lambda: type("Files", (), {"path": staticmethod(lambda _file: FIXTURE)})())


async def test_the_bodies_listed_are_the_ones_section_1_carries() -> None:
    assert [name for _, name in await bodies.listed_in(FIXTURE)] == await _tables()


async def test_who_holds_each_body_is_what_the_checks_read_before() -> None:
    """`scripts/check-minutes-index.py` brackets each handover between two snapshots of the file by
    who section 1 names, keyed by the slug of the body's name - as it read them off the parser."""
    section = (await CommitteeInfoParser(FIXTURE).parse_txt()).committees
    before = {slugs.slugify_committee(c.name): c.chair_name for c in section.all_committees}
    for office in (*section.executive_officers, *section.additional_officers):
        before[slugs.slugify_committee(office.name)] = office.officer_name

    assert await bodies.holders_in(FIXTURE) == before


async def test_an_old_snapshot_the_record_would_refuse_is_still_read_whole() -> None:
    """The record takes neither an address that is not a uid nor two rows under one id, and the history
    has had both. Refused, the snapshot would leave every body in it out of the check's brackets, so
    a handover the board minuted after the file had it would read as explained."""
    ci_text = await CommitteeInfoParser(FIXTURE).parse_txt()
    pmc, office = ci_text.committees.pmcs[0], ci_text.committees.additional_officers[0]
    pmc.chair_email = "Ada.Lovelace@Example.org"
    # a row under another table's name - "V.P. Legal Affairs" beside the board's Legal Affairs
    ci_text.committees.additional_officers.append(office.model_copy(update={"name": pmc.name}))

    listed = committee_info.holders(ci_text)

    assert listed[slugs.slugify_committee(pmc.name)] == office.officer_name
    assert len(listed) == len([*ci_text.committees.all_committees, *ci_text.committees.executive_officers]) + (
        len(ci_text.committees.additional_officers) - 1
    )


@pytest.mark.parametrize(
    ("which", "old", "new"),
    [
        ("committee-info.txt", "Heiðrós Halldórsson (halldor)", "Heiðrós Halldórsson"),
        ("committee-info.yaml", ":tlps:", ":tlps: [unclosed"),
    ],
)
async def test_what_is_listed_is_read_from_section_1_alone(tmp_path: pathlib.Path, which, old, new) -> None:
    """A director written without a uid, or a yaml that will not parse, is wrong somewhere other
    than in section 1 - and is no reason to say nothing about which bodies exist."""
    for name in ("committee-info.txt", "committee-info.yaml"):
        shutil.copy(FIXTURE.parent / name, tmp_path / name)
    path = tmp_path / which
    text = path.read_text(encoding="utf-8")
    assert old in text, f"nothing to break: {old!r}"
    path.write_text(text.replace(old, new, 1), encoding="utf-8")

    assert [name for _, name in await bodies.listed_in(tmp_path / "committee-info.txt")] == await _tables()


async def test_a_body_the_record_has_and_the_files_do_not_is_listed() -> None:
    """Of record, the files are rendered from the record - so what is listed is the record's answer."""
    roster = await _record()
    roster.bodies["newproject"] = Body(id="newproject", kind=Kind.PMC, name="New Project", chair="bt")

    assert "New Project" in [name for _, name in bodies.listed_by(roster)]


async def test_a_body_the_record_has_ended_is_not_listed_though_the_files_still_have_it() -> None:
    roster = await _record()
    roster.bodies["arbustum"].retired = "2025-06-18"

    assert "Arbustum" in await _tables()
    assert "Arbustum" not in [name for _, name in bodies.listed_by(roster)]


async def test_a_body_the_record_renamed_is_listed_under_its_new_name() -> None:
    roster = await _record()
    roster.bodies["arbustum"].name = "Arboretum"

    names = [name for _, name in bodies.listed_by(roster)]

    assert "Arboretum" in names and "Arbustum" not in names


def test_a_record_never_seeded_cannot_say_which_bodies_exist() -> None:
    """Rather than answer that none do, which every page would publish as every body wound up."""
    with pytest.raises(ValueError, match="never been seeded"):
        bodies.listed_by(store.Roster(bodies={}, layout=None))


async def test_of_record_what_is_listed_is_the_records(app, monkeypatch) -> None:
    stored = await _record()
    stored.bodies["newproject"] = Body(id="newproject", kind=Kind.PMC, name="New Project")
    _of_record(monkeypatch, stored)
    monkeypatch.setattr(config.get().roster, "reporting_section", False)
    monkeypatch.setattr(config.get().roster, "of_record", True)

    assert "New Project" in [name for _, name in await bodies.listed()]


async def test_of_record_but_never_seeded_what_is_listed_is_the_files(app, monkeypatch) -> None:
    _of_record(monkeypatch, store.Roster(bodies={}, layout=None))
    monkeypatch.setattr(config.get().roster, "reporting_section", False)
    monkeypatch.setattr(config.get().roster, "of_record", True)

    assert [name for _, name in await bodies.listed()] == await _tables()


async def test_until_the_record_is_of_record_what_is_listed_is_the_files(app, monkeypatch) -> None:
    _of_record(monkeypatch, None)
    monkeypatch.setattr(config.get().roster, "of_record", False)

    assert [name for _, name in await bodies.listed()] == await _tables()


# --- podlings --------------------------------------------------------------------------------------


@pytest.fixture
async def director(authenticated_client, monkeypatch):
    """jorn, a director, signed in: an account the roster knows, holding neither role it gives - and the roles not
    read again, from a directory that would know nobody."""
    roles.holding(monkeypatch, known=["jorn"])

    async def held() -> None:
        pass

    monkeypatch.setattr(roster_roles, "refresh", held)
    return await authenticated_client("jorn")


GRADUATED = Podling(
    id="otava", name="Otava", description="", status="graduated", ended="2025-09-17", aliases=("hunter",)
)
INCUBATING = Podling(id="foo", name="Foo", description="a framework for building foo", status="current")


def test_every_id_a_podling_was_filed_under_counts_as_incubated() -> None:
    assert podlings.ids([GRADUATED, INCUBATING]) == {"otava", "hunter", "foo"}


def test_only_a_podling_still_incubating_can_graduate() -> None:
    assert podlings.incubating([GRADUATED, INCUBATING]) == [INCUBATING]


def test_a_podling_document_leaves_out_what_the_register_does_not_say() -> None:
    assert podlings.document(GRADUATED) == {
        "id": "otava",
        "name": "Otava",
        "status": "graduated",
        "ended": "2025-09-17",
        "former": ["hunter"],
    }
    assert podlings.document(INCUBATING) == {
        "id": "foo",
        "name": "Foo",
        "status": "current",
        "description": "a framework for building foo",
    }


async def test_anyone_signed_in_reads_the_podlings(director) -> None:
    response = await director.get("/api/roster/podlings")

    assert response.status_code == 200
    found = {document["id"]: (document["status"], document.get("ended")) for document in await response.get_json()}
    assert found == {"foo": ("current", None), "bar": ("current", None), "oldgrad": ("graduated", "2016-01-01")}, (
        "every podling, not only the ones the graduation picker offers"
    )


async def test_an_unreadable_register_is_said_rather_than_answered_empty(director, monkeypatch) -> None:
    async def unreadable(_path: pathlib.Path) -> list[Podling]:
        raise ElementTree.ParseError("not well-formed")

    monkeypatch.setattr(podlings, "from_file", unreadable)

    assert (await director.get("/api/roster/podlings")).status_code == 503


async def test_without_a_working_copy_the_podlings_are_the_incubator_s_published_ones(
    director, working_copy: pathlib.Path, monkeypatch
) -> None:
    """#471: an instance run without the Incubator's data still answers, from incubator.apache.org."""
    (working_copy / "incubator" / "podlings.xml").unlink()

    async def published(url: str = podlings.PODLINGS_XML_URL) -> list[Podling]:
        assert url == podlings.PODLINGS_XML_URL
        return [Podling(id="sprout", name="Sprout", description="", status="current")]

    monkeypatch.setattr(podlings, "from_url", published)

    response = await director.get("/api/roster/podlings")

    assert response.status_code == 200
    assert await response.get_json() == [{"id": "sprout", "name": "Sprout", "status": "current"}]


async def test_asked_not_to_fetch_without_a_working_copy_the_register_is_unavailable(
    director, working_copy: pathlib.Path, monkeypatch
) -> None:
    """`?fetch=false` is how a reader of the record asks: it reads BAT's working copy, and never asks
    incubator.apache.org on a timer. Without one the answer is 503, not the published copy."""
    (working_copy / "incubator" / "podlings.xml").unlink()

    fetched = []

    async def published(url: str = podlings.PODLINGS_XML_URL) -> list[Podling]:
        fetched.append(url)
        return [Podling(id="sprout", name="Sprout", description="", status="current")]

    monkeypatch.setattr(podlings, "from_url", published)

    assert (await director.get("/api/roster/podlings?fetch=false")).status_code == 503
    assert fetched == [], "asked not to fetch, and fetched the published register"


async def test_asked_not_to_fetch_the_working_copy_answers_as_it_does_otherwise(director) -> None:
    fetching = await director.get("/api/roster/podlings")
    not_fetching = await director.get("/api/roster/podlings?fetch=false")

    assert (fetching.status_code, not_fetching.status_code) == (200, 200)
    assert await not_fetching.get_json() == await fetching.get_json()


async def test_reading_the_podlings_does_not_update_the_working_copy(director, monkeypatch) -> None:
    """A GET is a read: the working copy is brought up to date by pubsub and by a publish."""

    async def no_update() -> None:
        raise AssertionError("a read of the podlings ran svn update")

    monkeypatch.setattr(roster_files.get(), "update_podlings", no_update)

    assert (await director.get("/api/roster/podlings")).status_code == 200


AMBER = Podling(id="amber", name="Amber", description="", status="graduated", aliases=("oltu",), resolution="Oltu")
DERBY = Podling(id="derby", name="Derby", description="", status="graduated", resolution="DB Derby")
ZIPKIN = Podling(id="zipkin", name="Zipkin", description="", status="retired", resolution="OpenZipkin")
OTAVA = Podling(id="otava", name="Otava", description="", status="current", aliases=("hunter",))


def test_a_podling_is_called_what_it_became_where_that_is_one_of_its_own_ids() -> None:
    """Amber is filed as `amber`, with `oltu` beside it, and became Oltu."""
    assert podlings.now_called(AMBER) == "Oltu"


def test_where_it_went_is_not_what_it_was_called() -> None:
    """Derby became part of DB, and Zipkin left the Foundation as OpenZipkin: neither was renamed."""
    assert podlings.now_called(DERBY) == "Derby"
    assert podlings.now_called(ZIPKIN) == "Zipkin"


def test_every_name_a_renamed_podling_was_filed_under_points_at_its_name_now() -> None:
    assert podlings.renamed([AMBER, OTAVA]) == [("Amber", "Oltu"), ("amber", "Oltu"), ("hunter", "Otava")]


def test_a_podling_that_did_not_rename_says_nothing() -> None:
    """Including one filed under an id its name does not spell: that is the one name it has, not two."""
    hdt = Podling(id="hdt", name="Hadoop Development Tools (HDT)", description="", status="retired")

    assert podlings.renamed([DERBY, ZIPKIN, INCUBATING, hdt]) == []


def test_an_id_that_is_another_podling_s_is_where_it_went_not_a_name() -> None:
    """podlings.xml lists `ode` among Agila's ids and links "ODE": "Project activity transferred to
    another Incubator project". ODE is a podling of its own, so Agila keeps its own name and page."""
    agila = Podling(id="agila", name="Agila", description="", status="retired", aliases=("ode",), resolution="ODE")
    ode = Podling(id="ode", name="ODE", description="", status="graduated")

    assert podlings.renamed([agila, ode]) == []


async def test_reading_the_register_changes_no_name(running_app, monkeypatch) -> None:
    """Name lookup is the whole process's, and a reader of the record folds the register it reads
    (`names.fold_register`). A read that only answers - `GET /api/roster/podlings` - must not fold
    under a re-index that is reading by another copy's names."""

    async def otava_as_hunter(_path: pathlib.Path) -> list[Podling]:
        return [OTAVA]

    monkeypatch.setattr(podlings, "from_file", otava_as_hunter)
    async with running_app.app_context():
        try:
            assert await podlings.register(update=False) == [OTAVA]
            assert slugs.slugify_committee("Hunter") == "hunter"
        finally:
            aliases.fold_podling_names([])


async def test_each_podling_that_renamed_says_what_it_is_called_now_and_was_called_before(
    director, monkeypatch
) -> None:
    """What a reader folds into name lookup comes with the podlings, so the fold needs nothing else of the
    roster - committee-info least of all. Read over the whole register: Agila lists `ode` and links "ODE",
    which is a podling of its own, so Agila did not rename."""

    agila = Podling(id="agila", name="Agila", description="", status="retired", aliases=("ode",), resolution="ODE")
    ode = Podling(id="ode", name="ODE", description="", status="graduated")

    async def register(update: bool = True) -> list[Podling]:
        return [AMBER, OTAVA, DERBY, agila, ode]

    monkeypatch.setattr(podlings, "read", register)

    answered = {
        document["id"]: document.get("renamed")
        for document in await (await director.get("/api/roster/podlings")).get_json()
    }

    assert answered == {
        "amber": {"name": "Oltu", "former": ["Amber", "amber"]},
        "otava": {"name": "Otava", "former": ["hunter"]},
        "derby": None,
        "agila": None,
        "ode": None,
    }
