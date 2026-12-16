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

"""What the secretary's apply asks before it carries a resolution out, answered by the record once it is
of record (`app.roster.trial`). The claim is that the record answers as the files it renders do, so an
apply moved off the files parks and carries out the same resolutions it did on them."""

from __future__ import annotations

import dataclasses
import pathlib
from typing import Any, Final

import pytest

from app import config
from app.actions.board_record_client import ESTABLISH_OFFICE, RENAME
from app.committee_info_file.holdings import FileHoldings
from app.committee_info_file.model import CommitteeInfo, CommitteeInfoYaml
from app.committee_info_file.parser import CommitteeInfoParser
from app.roster import committee_info, store
from app.roster import trial as roster_trial
from app.roster.trial import Trial

FIXTURE = pathlib.Path(__file__).parents[1] / "data" / "wc" / "committers" / "board" / "committee-info.txt"


async def _both() -> tuple[FileHoldings, Trial, store.Roster]:
    parser = CommitteeInfoParser(FIXTURE)
    ci_text, ci_yaml = await parser.parse_txt(), await parser.parse_yaml()
    bodies, layout = committee_info.read(ci_text, ci_yaml)
    roster = store.Roster(bodies=bodies, layout=layout)
    return FileHoldings(ci_text, ci_yaml), Trial(roster, {}), roster


async def test_the_record_answers_what_the_files_answer() -> None:
    files, record, roster = await _both()
    section = files.ci_text.committees
    names = {
        *(c.name for c in section.all_committees),
        *(o.name for o in (*section.executive_officers, *section.additional_officers)),
        *(block.name for block in files.ci_text.membership.committees),
        # and every name the record holds, which is more than the files list: yaml-only committees
        *(body.name for body in roster.bodies.values()),
        "Nothing Of That Name",
    }

    for question in ("has_committee", "has_pmc", "has_pmc_roster", "can_change_officer", "can_add_office"):
        answers = {name: (getattr(files, question)(name), getattr(record, question)(name)) for name in names}
        assert {name for name, (a, b) in answers.items() if a != b} == set(), question
    assert {name: files.can_remove_office(name) for name in names} == {
        name: record.can_remove_office(name) for name in names
    }
    for name in names:
        written = sorted((uid, name) for uid, name in files.pmc_members(name) if uid is not None)
        assert sorted(record.pmc_members(name)) == written, name
    ids = [*files.ci_yaml.data.get(":cttees", {}), *files.ci_yaml.data.get(":tlps", {}), *roster.bodies, "no-such-id"]
    assert {i: files.has_id(i) for i in ids} == {i: record.has_id(i) for i in ids}


async def test_a_resolution_laid_over_the_trial_is_what_the_next_one_is_asked_of() -> None:
    """The apply wrote the files resolution by resolution, so the meeting's second resolution was asked
    of the files the first had left. Of record the first is only published, and reaches the record
    later - so it is laid over the trial, and the record itself is left as it was."""
    _, record, roster = await _both()
    assert record.has_pmc("Arbustum") and not record.has_pmc("Arboretum")

    record.lay(
        {
            "meeting": "2025-06-18",
            "decisions": [
                {
                    "title": "Rename Apache Arbustum to Apache Arboretum",
                    "actions": [
                        {
                            "verb": RENAME,
                            "project": "arboretum",
                            "previous": "arbustum",
                            "name": "Arboretum",
                            "previous_name": "Arbustum",
                        }
                    ],
                }
            ],
        }
    )

    assert (record.has_pmc("Arboretum"), record.has_pmc("Arbustum"), record.has_id("arboretum")) == (True, False, True)
    assert "arbustum" in roster.bodies and "arboretum" not in roster.bodies, "the record itself was changed"


async def test_what_the_roster_would_refuse_is_said_by_the_trial() -> None:
    """The roster refuses an office created under a committee's id, and the apply parks such a change
    rather than mailing its officer for a record that will never hold them."""
    _, record, _ = await _both()

    refused = record.lay(
        {
            "meeting": "2025-06-18",
            "decisions": [
                {
                    "title": "Establish the office of Vice President, Carrack",
                    "actions": [{"verb": ESTABLISH_OFFICE, "project": "carrack", "name": "Carrack", "holder": "kaz"}],
                }
            ],
        }
    )

    assert refused == ["carrack is a committee's id; an office cannot be created under it"]
    assert record.has_committee("Carrack"), "a refused decision changes nothing"


async def test_a_resolution_that_raises_as_it_is_laid_leaves_the_trial_as_it_was(monkeypatch) -> None:
    """The apply parks it and goes on to the next resolution, which is asked of the record the trial
    renders after it is laid - so what the first did part way through must not be in it."""
    from app.roster import feed

    _, record, _ = await _both()
    apply_document = feed.apply_document

    def half(roster: store.Roster, document: dict) -> tuple:
        del roster.bodies["arbustum"]
        raise RuntimeError("part way through")

    monkeypatch.setattr(feed, "apply_document", half)

    with pytest.raises(RuntimeError):
        record.lay({"meeting": "2025-06-18", "decisions": []})
    monkeypatch.setattr(feed, "apply_document", apply_document)
    assert record.lay({"meeting": "2025-06-18", "decisions": []}) == [], "the next resolution was refused"

    assert record.has_pmc("Arbustum")


async def test_of_record_the_apply_seeds_a_record_never_seeded_before_it_asks_it(
    running_app, board_records_fake, monkeypatch
) -> None:
    """The checklist and the preview ask the files of a record never seeded; the apply goes on to act on
    the answer, so it seeds the record first and asks that. Seeding asks the board records feed."""
    monkeypatch.setattr(config.get().board_records, "url", board_records_fake.url)
    monkeypatch.setattr(config.get().roster, "of_record", True)
    async with running_app.app_context():
        assert not await store.is_seeded()
        previewed = await roster_trial.holdings()
        seeded_by_the_preview = await store.is_seeded()
        asked = await roster_trial.holdings(at_head=True)
        seeded = await store.is_seeded()

    assert (type(previewed), seeded_by_the_preview) == (FileHoldings, False)
    assert seeded
    assert isinstance(asked, Trial)


async def test_a_resolution_whose_rendering_raises_leaves_the_trial_as_it_was(monkeypatch) -> None:
    from app.roster import rendering

    _, record, _ = await _both()
    render_models = rendering.render_models

    def unrenderable(*_args, **_kwargs):
        raise RuntimeError("part way through")

    monkeypatch.setattr(rendering, "render_models", unrenderable)
    with pytest.raises(RuntimeError):
        record.lay(
            {
                "meeting": "2025-06-18",
                "decisions": [
                    {
                        "title": "Rename Apache Arbustum to Apache Arboretum",
                        "actions": [
                            {
                                "verb": RENAME,
                                "project": "arboretum",
                                "previous": "arbustum",
                                "name": "Arboretum",
                                "previous_name": "Arbustum",
                            }
                        ],
                    }
                ],
            }
        )
    monkeypatch.setattr(rendering, "render_models", render_models)
    record.lay({"meeting": "2025-06-18", "decisions": []})

    assert (record.has_pmc("Arbustum"), record.has_pmc("Arboretum")) == (True, False)


# --- the trial as BAT core asks it: `tried`, which BAT's client asks --------------------------------


@dataclasses.dataclass
class _Asked(FileHoldings):
    """The trial as BAT's client holds it (`app.roster.client.Trial` there): the models `tried` answers, and every
    document it took so far, laid again under each one laid after."""

    laid: list[dict[str, Any]] = dataclasses.field(default_factory=list)

    async def lay(self, document: dict[str, Any]) -> list[str]:
        refused, self.ci_text, self.ci_yaml = await _tried([*self.laid, document])
        if not refused:
            self.laid.append(document)
        return refused


async def _tried(documents: list[dict[str, Any]]) -> tuple[list[str], CommitteeInfo, CommitteeInfoYaml]:
    """What the roster refuses of the last of `documents`, and the models it renders then."""
    answer = await roster_trial.tried(documents)
    assert answer is not None, "not of record"
    *_, refused = answer["refused"] or [[]]
    ci_text = CommitteeInfo.model_validate(answer["committee_info"])
    return refused, ci_text, CommitteeInfoYaml.model_validate(answer["committee_info_yaml"])


async def _trial() -> _Asked:
    _refused, ci_text, ci_yaml = await _tried([])
    return _Asked(ci_text, ci_yaml)


_ARBORETUM: Final = {
    "meeting": "2025-06-18",
    "decisions": [
        {
            "title": "Rename Apache Arbustum to Apache Arboretum",
            "actions": [
                {
                    "verb": RENAME,
                    "project": "arboretum",
                    "previous": "arbustum",
                    "name": "Arboretum",
                    "previous_name": "Arbustum",
                }
            ],
        }
    ],
}
_ARBOREAL: Final = {
    "meeting": "2025-06-18",
    "decisions": [
        {
            "title": "Rename Apache Arboretum to Apache Arboreal",
            "actions": [
                {
                    "verb": RENAME,
                    "project": "arboreal",
                    "previous": "arboretum",
                    "name": "Arboreal",
                    "previous_name": "Arboretum",
                }
            ],
        }
    ],
}
_CARRACK_OFFICE: Final = {
    "meeting": "2025-06-18",
    "decisions": [
        {
            "title": "Establish the office of Vice President, Carrack",
            "actions": [{"verb": ESTABLISH_OFFICE, "project": "carrack", "name": "Carrack", "holder": "kaz"}],
        }
    ],
}


@pytest.fixture
async def of_record(running_app, monkeypatch):
    """The roster of record, its record seeded from the fixture's files, inside the app."""
    from app.roster import working_copy

    monkeypatch.setattr(config.get().roster, "of_record", True)
    async with running_app.app_context():
        await store.seed(*await working_copy.get().load_ci(), None)
        yield


async def test_what_tried_answers_answers_what_the_roster_s_own_trial_does(of_record) -> None:
    """BAT's client holds the models of the files the record renders, as the roster's own trial does, and
    asks them what the apply asked the files before the flip. The two answer every question alike."""
    from app.roster import rendering

    asked = await _trial()
    roster = await store.load()
    assert roster.layout is not None
    own = Trial(roster, await rendering.named(roster.bodies, roster.layout))

    names = (
        {body.name for body in roster.bodies.values()}
        | {block.name for block in own.ci_text.membership.committees}
        | {"Nothing Of That Name"}
    )
    for question in ("has_committee", "has_pmc", "has_pmc_roster", "can_change_officer", "can_add_office"):
        differ = {name for name in names if getattr(own, question)(name) != getattr(asked, question)(name)}
        assert differ == set(), question
    assert {name: own.can_remove_office(name) for name in names} == {
        name: asked.can_remove_office(name) for name in names
    }
    assert {name: own.pmc_members(name) for name in names} == {name: asked.pmc_members(name) for name in names}
    ids = [*roster.bodies, "no-such-id"]
    assert {i: own.has_id(i) for i in ids} == {i: asked.has_id(i) for i in ids}
    assert (asked.ci_text, asked.ci_yaml) == (own.ci_text, own.ci_yaml)


async def test_a_later_lay_is_laid_over_what_an_earlier_lay_took(of_record) -> None:
    """Each lay asks the roster again, and the roster lays every document the trial took before it first:
    the meeting's second resolution is asked of the record the first leaves, and the record itself is
    left as it was."""

    asked = await _trial()

    assert await asked.lay(_ARBORETUM) == []
    assert await asked.lay(_ARBOREAL) == [], "the second rename was laid over a record without the first"

    assert (asked.has_pmc("Arboreal"), asked.has_pmc("Arboretum"), asked.has_pmc("Arbustum")) == (True, False, False)
    assert asked.laid == [_ARBORETUM, _ARBOREAL]
    assert "arbustum" in (await store.load()).bodies, "the record itself was changed"


async def test_a_document_the_roster_refuses_is_not_laid_again(of_record) -> None:

    asked = await _trial()

    assert await asked.lay(_CARRACK_OFFICE) == ["carrack is a committee's id; an office cannot be created under it"]
    assert await asked.lay(_ARBORETUM) == []

    assert asked.laid == [_ARBORETUM]
    assert asked.has_committee("Carrack") and asked.has_pmc("Arboretum")


async def test_each_lay_is_laid_over_the_record_as_it_is_then(of_record, monkeypatch) -> None:
    """The roster keeps no trial between two asks: a write to the record between two lays is in the
    second answer, under every document laid before it."""

    asked = await _trial()
    assert await asked.lay(_ARBORETUM) == []

    moved = await store.load()
    del moved.bodies["carrack"]
    load = store.load

    async def written_since() -> store.Roster:
        await load()
        return moved

    monkeypatch.setattr(store, "load", written_since)
    assert await asked.lay(_ARBOREAL) == []

    assert (asked.has_pmc("Arboreal"), asked.has_committee("Carrack")) == (True, False)


async def test_before_the_flip_there_is_no_trial_and_the_files_answer(running_app) -> None:
    async with running_app.app_context():
        assert await roster_trial.tried([]) is None
        asked = await roster_trial.holdings()

    assert type(asked) is FileHoldings
    assert asked.has_pmc("Arbustum")


async def test_what_a_refused_document_did_before_it_was_refused_is_not_kept(of_record) -> None:
    """The roster lays a document's decisions one by one and refuses what it cannot carry, so a refused
    document may have changed the record part way. None of it is kept, and what was taken before it is."""

    asked = await _trial()
    assert await asked.lay(_ARBOREAL | {"decisions": [*_ARBORETUM["decisions"], *_ARBOREAL["decisions"]]}) == []
    half = {"meeting": "2025-06-18", "decisions": [*_CARRACK_OFFICE["decisions"]]}
    half["decisions"].insert(
        0,
        {
            "title": "Rename Apache Boyau to Apache Boyaux",
            "actions": [
                {"verb": RENAME, "project": "boyaux", "previous": "boyau", "name": "Boyaux", "previous_name": "Boyau"}
            ],
        },
    )

    assert await asked.lay(half) == ["carrack is a committee's id; an office cannot be created under it"]

    assert (asked.has_pmc("Boyau"), asked.has_pmc("Boyaux")) == (True, False), "half a refused document was kept"
    assert asked.has_pmc("Arboreal"), "what was taken before it was lost with it"


async def test_what_tried_answers_is_the_models_the_roster_rendered_whatever_the_names(of_record) -> None:
    """Rendered as text and read back, a name with two spaces in it is another name, one that starts with
    a digit or a full stop loses its row or its first character, and a trailing space is cut: the
    apply would park a resolution on a committee the record holds. So the trial answers the models."""
    from app.actions.board_record_client import ESTABLISH
    from app.roster import rendering

    names = {"twospaces": "Two  Spaces", "fourstore": "4store", "dotted": ".Dotted", "trailing": "Trailing "}
    established = {
        "meeting": "2025-06-18",
        "decisions": [
            {
                "title": f"Establish the Apache {name} Project",
                "actions": [{"verb": ESTABLISH, "project": pid, "name": name, "chair": "kaz", "members": ["kaz"]}],
            }
            for pid, name in names.items()
        ],
    }
    asked = await _trial()
    loaded = await store.load()
    assert loaded.layout is not None
    own = Trial(loaded, await rendering.named(loaded.bodies, loaded.layout))

    assert (await asked.lay(established), own.lay(established)) == ([], [])

    assert {name: asked.has_committee(name) for name in names.values()} == dict.fromkeys(names.values(), True)
    assert {name: asked.has_pmc_roster(name) for name in names.values()} == dict.fromkeys(names.values(), True)
    assert (asked.ci_text, asked.ci_yaml) == (own.ci_text, own.ci_yaml)
