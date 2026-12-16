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

"""What the roster says each body and podling that renamed is called now, and what it went by before.

One shape from both files - committee-info's `:previous_name:` (the record's `former`, of record) and
podlings.xml - that name lookup is folded from and `GET /api/roster/names` gives out, so that nothing
else reads either file to learn what something is called.
"""

from __future__ import annotations

import pathlib

import pydantic
import pytest
import yaml

from app import aliases, config, slugs
from app.committee_info_file.model import CommitteeInfoYaml
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import bodies, committee_info, names, podlings, store, working_copy
from app.roster import roles as roster_roles
from app.roster.podlings import Podling
from app.roster.record import Body, Former, Kind
from tests.fakes import roles

FIXTURE = pathlib.Path(__file__).parents[1] / "data" / "wc" / "committers" / "board" / "committee-info.txt"
AMBER = Podling(id="amber", name="Amber", description="", status="graduated", aliases=("oltu",), resolution="Oltu")
OTAVA = Podling(id="otava", name="Otava", description="", status="current", aliases=("hunter",))
FOO = Podling(id="foo", name="Foo", description="", status="current")
# its link is its own id, written as a name: what it is called now, and nothing it was called before
CLI = Podling(id="cli", name="CLI", description="", status="retired", resolution="cli")
CAUSEWAY_YAML = CommitteeInfoYaml(data={":tlps": {"causeway": {":name": "Causeway", ":previous_name": "Isis"}}})
# a rename committee-info.yaml alone states: aliases.yaml reads Isis as Causeway already
SOURCELUME_YAML = CommitteeInfoYaml(data={":tlps": {"sourcelume": {":name": "Sourcelume", ":previous_name": "Boyau"}}})
LUMEN = names.Renamed("lumen", "Lumen", ("Boyau", "Sourcelume"))


@pytest.fixture(autouse=True)
def _unfolded():
    """Name lookup is the whole process's: what a test folds is unsaid after it."""
    yield
    aliases.fold_previous_names([])
    aliases.fold_podling_names([])


@pytest.fixture
def jorn(app, monkeypatch) -> None:
    """jorn, who signs in with no role, is somebody the roster knows, and the roles are not read again over that."""
    roles.holding(monkeypatch, known=["jorn"])

    async def held() -> None:
        pass

    monkeypatch.setattr(roster_roles, "refresh", held)


async def _files_with_a_rename() -> tuple:
    """The fixture's committee-info, with the security team once called something else. Its yaml calls
    it "Security" and section 1 "Security Team", which is the difference the answer must not show."""
    parser = CommitteeInfoParser(FIXTURE)
    ci_txt, ci_yaml = await parser.parse_txt(), await parser.parse_yaml()
    ci_yaml.data[":cttees"]["security"][":previous_name"] = "Infosec"
    return ci_txt, ci_yaml


def _from(ci_txt, ci_yaml):
    async def load_ci():
        return ci_txt, ci_yaml

    return lambda: type("Files", (), {"load_ci": staticmethod(load_ci)})()


def test_a_podling_is_called_what_the_register_says_it_became_and_was_every_other_name() -> None:
    assert names.of_register([AMBER, OTAVA, FOO, CLI]) == [
        names.Renamed("amber", "Oltu", ("Amber", "amber")),
        names.Renamed("otava", "Otava", ("hunter",)),
    ]


def test_a_body_was_called_what_committee_info_says_it_was() -> None:
    assert names.of_committee_info(CAUSEWAY_YAML) == [names.Renamed("causeway", "Causeway", ("Isis",))]


def test_a_body_was_called_every_name_the_record_says_it_was() -> None:
    lumen = Body(
        id="lumen",
        kind=Kind.PMC,
        name="Lumen",
        former=[Former(id="boyau", name="Boyau"), Former(id="sourcelume", name="Sourcelume")],
    )

    assert names.of_record([lumen, Body(id="foo", kind=Kind.PMC, name="Foo")]) == [LUMEN]


def test_a_body_that_renamed_is_one_body() -> None:
    names.fold_bodies(names.of_committee_info(SOURCELUME_YAML))

    assert slugs.slugify_committee("Boyau") == "sourcelume"


def test_a_podling_that_renamed_is_one_podling() -> None:
    assert names.fold_register([OTAVA]) == [OTAVA]

    assert slugs.slugify_committee("Hunter") == "otava"


def test_the_two_are_folded_apart() -> None:
    """The committees load with the roster and the register with a reader of the record, so folding
    either must not unsay the other."""
    names.fold_bodies(names.of_committee_info(SOURCELUME_YAML))
    names.fold_register([OTAVA])
    names.fold_bodies(names.of_committee_info(SOURCELUME_YAML))
    names.fold_register([OTAVA])

    assert slugs.slugify_committee("Hunter") == "otava"
    assert slugs.slugify_committee("Boyau") == "sourcelume"


async def test_of_record_every_name_the_record_has_is_folded(app, monkeypatch) -> None:
    """The yaml rendered from the record keeps only the last former name (`:previous_name:`), so a
    body renamed twice would be two bodies to name lookup if the yaml alone were folded. Folded here as BAT core
    folds what the roster answers (`aliases.fold_renamed_bodies`)."""
    ci_txt, ci_yaml = await _files_with_a_rename()
    found, layout = committee_info.read(ci_txt, ci_yaml)
    found["security"].former.insert(0, Former(id="secteam", name="SecTeam"))

    async def load() -> store.Roster:
        return store.Roster(bodies=found, layout=layout)

    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().roster, "of_record", True)

    current = await bodies.current()
    # under the yaml's name, as the files fold until the flip: a different spelling could be another id
    assert current.renamed == [names.Renamed("security", "Security", ("SecTeam", "Infosec"))]

    names.fold_bodies(current.renamed)

    assert slugs.slugify_committee("SecTeam") == slugs.slugify_committee("Infosec") == "security"


async def test_until_of_record_a_body_is_called_what_section_1_lists(app, monkeypatch) -> None:
    monkeypatch.setattr(working_copy, "get", _from(*await _files_with_a_rename()))
    monkeypatch.setattr(config.get().roster, "of_record", False)

    assert await bodies.renamed() == [names.Renamed("security", "Security Team", ("Infosec",))]


async def test_the_answer_does_not_move_at_the_flip(app, monkeypatch) -> None:
    """Seeded from the same files, the record answers what the files did: the same bodies, the same
    names now, in the same order - by id, where section 1 lists the security team before brand
    management and the store loads its rows by id."""
    ci_txt, ci_yaml = await _files_with_a_rename()
    ci_yaml.data[":cttees"]["brand"][":previous_name"] = "Trademarks"
    monkeypatch.setattr(working_copy, "get", _from(ci_txt, ci_yaml))
    monkeypatch.setattr(config.get().roster, "of_record", False)
    from_the_files = await bodies.renamed()
    found, layout = committee_info.read(ci_txt, ci_yaml)

    async def load() -> store.Roster:
        return store.Roster(bodies=dict(sorted(found.items())), layout=layout)

    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(config.get().roster, "of_record", True)

    assert from_the_files == [
        names.Renamed("brand", "Brand Management", ("Trademarks",)),
        names.Renamed("security", "Security Team", ("Infosec",)),
    ]
    assert await bodies.renamed() == from_the_files


async def test_of_record_what_was_renamed_is_the_records(app, monkeypatch) -> None:
    """Once a rename is applied to the record, the files can carry only its last former name."""
    ci_txt, ci_yaml = await _files_with_a_rename()
    found, layout = committee_info.read(ci_txt, ci_yaml)
    found["security"].former.insert(0, Former(id="secteam", name="SecTeam"))

    async def load() -> store.Roster:
        return store.Roster(bodies=found, layout=layout)

    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(working_copy, "get", _from(ci_txt, ci_yaml))
    monkeypatch.setattr(config.get().roster, "of_record", True)

    assert await bodies.renamed() == [names.Renamed("security", "Security Team", ("SecTeam", "Infosec"))]


async def test_of_record_but_never_seeded_what_was_renamed_is_the_files(app, monkeypatch) -> None:
    async def load() -> store.Roster:
        return store.Roster(bodies={}, layout=None)

    monkeypatch.setattr(store, "load", load)
    monkeypatch.setattr(working_copy, "get", _from(*await _files_with_a_rename()))
    monkeypatch.setattr(config.get().roster, "of_record", True)

    assert await bodies.renamed() == [names.Renamed("security", "Security Team", ("Infosec",))]


async def test_anyone_signed_in_reads_what_was_renamed(authenticated_client, jorn, monkeypatch) -> None:
    client = await authenticated_client("jorn")

    async def register(update: bool = True) -> list[Podling]:
        return [OTAVA, FOO]

    async def renamed() -> list[names.Renamed]:
        return names.of_committee_info(SOURCELUME_YAML)

    monkeypatch.setattr(podlings, "register", register)
    monkeypatch.setattr(bodies, "renamed", renamed)

    response = await client.get("/api/roster/names")

    assert response.status_code == 200
    assert await response.get_json() == {
        "bodies": [{"id": "sourcelume", "name": "Sourcelume", "former": ["Boyau"]}],
        "podlings": [{"id": "otava", "name": "Otava", "former": ["hunter"]}],
    }
    assert slugs.slugify_committee("Hunter") == "hunter", "an answer folds no podling"
    assert slugs.slugify_committee("Boyau") == "boyau", "nor a body"


async def test_an_unreadable_register_is_said_rather_than_answered_empty(
    authenticated_client, jorn, monkeypatch
) -> None:
    client = await authenticated_client("jorn")

    async def unreadable(update: bool = True) -> None:
        return None

    monkeypatch.setattr(podlings, "register", unreadable)

    assert (await client.get("/api/roster/names")).status_code == 503


@pytest.mark.parametrize(
    "error",
    [
        yaml.YAMLError("mapping values are not allowed here"),
        committee_info.ReadingError("a director written without a uid"),
        FileNotFoundError("committee-info.txt"),
        pydantic.ValidationError.from_exception_data("CommitteeInfoYaml", []),
    ],
    ids=["yaml", "a row it cannot seed from", "missing", "not a mapping"],
)
async def test_an_unreadable_committee_info_is_said_rather_than_answered_empty(
    authenticated_client, jorn, monkeypatch, error
) -> None:
    client = await authenticated_client("jorn")

    async def unreadable() -> list[names.Renamed]:
        raise error

    monkeypatch.setattr(bodies, "renamed", unreadable)

    assert (await client.get("/api/roster/names")).status_code == 503


# --- what a reader of the answers folds, as BAT core does ---------------------------------------------------------------


def test_bat_core_folds_the_answer_as_the_roster_folds_what_it_read() -> None:
    """One fold, of one shape: what `GET /api/roster/bodies` and `GET /api/roster/podlings` write, and what the
    roster's own readers fold through `Renamed.document()`, read alike."""
    aliases.fold_renamed_bodies([LUMEN.document()])
    answered = podlings.documents([OTAVA, AMBER, FOO])
    aliases.fold_renamed_podlings(document["renamed"] for document in answered if "renamed" in document)
    by_answer = [slugs.slugify_committee(name) for name in ("Sourcelume", "Hunter", "Amber")]

    names.fold_bodies([LUMEN])
    names.fold_register([OTAVA, AMBER])

    by_the_roster = [slugs.slugify_committee(name) for name in ("Sourcelume", "Hunter", "Amber")]
    assert by_answer == by_the_roster == ["lumen", "otava", "oltu"], "each old name to the name now, not the id"
