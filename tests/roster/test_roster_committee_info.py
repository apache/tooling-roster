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

"""The roster record, read out of committee-info.txt and .yaml and rendered back into them.

The round trip: an unchanged record renders the files it was read from, byte for byte - the gate between
the files being of record and the record being so.

The fixture's addresses are rewritten to `@apache.org` first. Its people are anonymised onto
`example.org`, and a new row is written as `uid@apache.org`.
"""

from __future__ import annotations

import io
import pathlib
import re

import pytest

from app.committee_info_file.parser import CommitteeInfoParser
from app.committee_info_file.serializer import CommitteeInfoSerializer
from app.roster import changes, committee_info, rendering
from app.roster.layout import Person
from app.roster.record import BOARD, Kind

FIXTURE = pathlib.Path(__file__).parents[1] / "data" / "wc" / "committers" / "board"
MEETING = "2025-06-18"
NEW_PEOPLE = {
    "newchair": Person(uid="newchair", name="New Chair", email="newchair@apache.org"),
    "newbie": Person(uid="newbie", name="Newbie Member", email="newbie@apache.org"),
}


@pytest.fixture
async def files(tmp_path: pathlib.Path) -> CommitteeInfoParser:
    """The fixture with every address on apache.org, written the way the serializer lays it out -
    rewritten in the model rather than the text, since the address column is as wide as its longest."""
    ci_text = await CommitteeInfoParser(FIXTURE / "committee-info.txt").parse_txt()
    for entry in [
        *ci_text.committees.pmcs,
        *ci_text.committees.board_committees,
        *ci_text.committees.president_committees,
    ]:
        entry.chair_email = entry.chair_email.replace("@example.org", "@apache.org")
    for office in [*ci_text.committees.executive_officers, *ci_text.committees.additional_officers]:
        office.officer_email = office.officer_email.replace("@example.org", "@apache.org")
    for block in ci_text.membership.committees:
        for member in block.members:
            member.email = member.email.replace("@example.org", "@apache.org")
    output = io.StringIO()
    CommitteeInfoSerializer(ci_text).serialize(output)
    (tmp_path / "committee-info.txt").write_text(output.getvalue(), encoding="utf-8")
    (tmp_path / "committee-info.yaml").write_text(
        (FIXTURE / "committee-info.yaml").read_text(encoding="utf-8"), encoding="utf-8"
    )
    return CommitteeInfoParser(tmp_path / "committee-info.txt")


async def _read(files: CommitteeInfoParser):
    return committee_info.read(await files.parse_txt(), await files.parse_yaml(), files.yaml_path.read_text())


# --- the round trip -----------------------------------------------------------------------------


async def test_an_unchanged_record_renders_the_files_it_was_read_from(files) -> None:
    bodies, layout = await _read(files)

    assert rendering.render_txt(bodies, layout) == files.path.read_text(encoding="utf-8")
    assert rendering.render_yaml(bodies, layout) == files.yaml_path.read_text(encoding="utf-8")


async def test_the_fixture_itself_round_trips_untouched() -> None:
    parser = CommitteeInfoParser(FIXTURE / "committee-info.txt")
    bodies, layout = await _read(parser)

    assert rendering.render_txt(bodies, layout) == parser.path.read_text(encoding="utf-8")
    assert rendering.render_yaml(bodies, layout) == parser.yaml_path.read_text(encoding="utf-8")


async def test_a_yaml_name_of_its_own_is_carried_rather_than_missing(files) -> None:
    """Security is 'Security Team' in the text file and 'Security' in the yaml: one body, two names. The
    record holds the one section 1 lists, and the yaml's is written back as it was until the record
    renames the body."""
    bodies, layout = await _read(files)

    assert committee_info.gaps(bodies, layout) == []
    assert "  security:\n    :name: Security\n" in rendering.render_yaml(bodies, layout)
    bodies["security"].name = "Security Office"
    assert "  security:\n    :name: Security Office\n" in rendering.render_yaml(bodies, layout)


async def test_a_record_that_lost_a_fact_is_named_though_the_files_still_come_back(files) -> None:
    """Rendering an unchanged record writes what the layout remembers, so a record that lost a chair or
    a member renders the files it came from all the same. The round trip cannot see that; this does."""
    bodies, layout = await _read(files)
    bodies["arbustum"].chair = None
    bodies["arbustum"].pmc.clear()

    assert {
        "arbustum: the file names 'bt@apache.org', the record holds None",
        "arbustum: bt is on the file's roster and not the record's",
    } <= set(committee_info.gaps(bodies, layout))


async def test_the_record_holds_uids_and_dates_and_no_names(files) -> None:
    bodies, _ = await _read(files)

    arbustum = bodies["arbustum"]
    assert arbustum.chair == "bt"
    assert [(m.uid, m.joined) for m in arbustum.pmc] == [("bt", "2001-01-01")]
    assert "Brian" not in str(arbustum.document())
    assert bodies["treasurer"].holder == "kurt"


async def test_two_bodies_under_one_id_are_refused(files) -> None:
    ci_text, ci_yaml = await files.parse_txt(), await files.parse_yaml()
    ci_text.committees.executive_officers[0].name = "Arbustum"

    with pytest.raises(committee_info.ReadingError, match="arbustum"):
        committee_info.read(ci_text, ci_yaml)


# --- a committee that becomes an office ----------------------------------------------------------


async def test_a_committee_that_became_an_office_reads_back_as_the_office(files) -> None:
    """Read back, the yaml still has the committee, retired - which is the day the office began, not
    the office ending."""
    bodies, layout = await _read(files)
    changes.terminate(bodies, project="arbustum", on=MEETING)
    changes.take_over(bodies, office="arbustum", name="Arbustum", holder="newchair", on=MEETING)
    files.path.write_text(rendering.render_txt(bodies, layout, NEW_PEOPLE), encoding="utf-8")
    files.yaml_path.write_text(rendering.render_yaml(bodies, layout), encoding="utf-8")

    read, _ = await _read(files)

    office = read["arbustum"]
    assert (office.kind, office.holder, office.current) == (Kind.ADDITIONAL_OFFICE, "newchair", True)
    assert office.office_since == MEETING


# --- the board ----------------------------------------------------------------------------------


_DIRECTORS_TABLE = (
    "The ASF also has the following Directors:\n\n"
    "NAME\n"
    "----------\n"
    "Heiðrós Halldórsson (halldor)\n"
    "Αγαθάγγελος Κεδίκογλου (ked)\n"
    "Jessica Orn (jorn)\n"
)


def _edit(files, old: str, new: str) -> None:
    text = files.path.read_text(encoding="utf-8")
    assert old in text, f"nothing to edit: {old!r}"
    files.path.write_text(text.replace(old, new, 1), encoding="utf-8")


async def test_the_directors_are_the_boards_members(files) -> None:
    bodies, _ = await _read(files)

    board = bodies[BOARD]
    assert (board.kind, board.name) == (Kind.BOARD, "Board of Directors")
    assert board.members() == ["halldor", "ked", "jorn"]
    assert _DIRECTORS_TABLE in files.path.read_text(encoding="utf-8"), "the fixture's table moved"


async def test_a_director_resigning_and_one_seated_are_rendered(files) -> None:
    bodies, layout = await _read(files)
    changes.remove_pmc_member(bodies[BOARD], "ked", MEETING)
    changes.add_pmc_member(bodies[BOARD], "newbie", MEETING)

    txt = rendering.render_txt(bodies, layout, NEW_PEOPLE)

    assert "\nHeiðrós Halldórsson (halldor)\nJessica Orn (jorn)\nNewbie Member (newbie)\n" in txt
    assert "(ked)" not in txt


async def test_a_file_with_no_directors_has_no_board(files) -> None:
    _edit(files, _DIRECTORS_TABLE + "\n\n", "")

    bodies, layout = await _read(files)

    assert BOARD not in bodies
    assert rendering.render_txt(bodies, layout) == files.path.read_text(encoding="utf-8")


async def test_a_table_with_no_directors_comes_back_as_written(files) -> None:
    _edit(files, _DIRECTORS_TABLE.split("----------\n", 1)[1], "")

    bodies, layout = await _read(files)

    assert bodies[BOARD].members() == []
    assert rendering.render_txt(bodies, layout) == files.path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "row",
    ["    Jessica Orn (jorn)", "Jessica Orn", "Jessica Orn (Jorn)", "Jessica Orn(jorn)", "\tJessica Orn (jorn)"],
    ids=["indented", "no uid", "a capital", "no space", "a tab"],
)
async def test_a_row_not_written_name_and_uid_is_refused_and_kept(files, row: str) -> None:
    """Dropped from the reading, the director would read as having left, and the next commit would
    unseat them without a word. Indented, Whimsy would read the row as an office."""
    _edit(files, "Jessica Orn (jorn)\n", row + "\n")

    with pytest.raises(committee_info.ReadingError):
        await _read(files)

    ci_text = await files.parse_txt()
    output = io.StringIO()
    CommitteeInfoSerializer(ci_text).serialize(output)
    assert output.getvalue() == files.path.read_text(encoding="utf-8"), "BAT's own writes keep it as it was"


async def test_a_name_with_parentheses_is_read_to_its_last(files) -> None:
    _edit(files, "Jessica Orn (jorn)\n", "Jessica (Jess) Orn (jorn)\n")

    bodies, layout = await _read(files)

    assert bodies[BOARD].members() == ["halldor", "ked", "jorn"]
    assert rendering.render_txt(bodies, layout) == files.path.read_text(encoding="utf-8")


def _whimsy(txt: str) -> tuple[set[str], set[str], set[str], dict[str, str]]:
    """What Whimsy's `ASF::Committee.parse_committee_info_nocache` (lib/whimsy/asf/committee.rb) reads
    out of section 1, scan for scan: the committees with a chair, the other committees, the offices,
    and the paragraph each is under. Every one needs a line that starts with whitespace."""
    head = re.split(r"^\d\.", txt.split("\n* ", 1)[0], flags=re.MULTILINE)[1]
    head = re.sub(r"^\s+NAME\s+CHAIR\s*$", "", head, flags=re.MULTILINE)
    head = re.sub(r"^\s+Office\s+Officer\s*$", "", head, flags=re.MULTILINE | re.IGNORECASE)
    entry = r"^[ \t]+(\w.*?)(?:[ \t][ \t]|[ \t]?$)"
    chairs = set()
    for line in re.findall(r"^[ \t]+\w.*?[ \t]+.*[ \t]+<.*?@apache\.org>", head, flags=re.MULTILINE):
        if match := re.match(r"^[ \t]+(\w.*?)[ \t][ \t]+(.*)[ \t]+<(.*?)@apache\.org>", line):
            chairs.add(match.group(1))
    nonpmc_text = re.sub(
        r" Officers:.*", "", re.sub(r".*?also has ", "", head, count=1, flags=re.DOTALL), flags=re.DOTALL
    )
    nonpmcs = set(re.findall(entry, nonpmc_text, flags=re.MULTILINE))
    officer_text = re.sub(r".*?also has .*? Officers", "", head, count=1, flags=re.DOTALL)
    officers = set(re.findall(entry, officer_text, flags=re.MULTILINE))
    paragraphs = {}
    for part in re.split(r"^The ASF also has the following +", head, flags=re.MULTILINE)[1:]:
        for name in re.findall(entry, part, flags=re.MULTILINE):
            paragraphs[name] = part.split(":", 1)[0]
    return chairs, nonpmcs, officers, paragraphs


async def test_whimsy_reads_nothing_out_of_the_directors(files) -> None:
    """Whimsy reads every indented line of section 1: a committee and its chair where it has an
    @apache.org address, and after the Executive Officers an office whether it has one or not. A table
    it read would publish the directors - and its heading - as the Foundation's offices."""
    bodies, layout = await _read(files)
    txt = rendering.render_txt(bodies, layout)
    without = rendering.render_txt({body_id: body for body_id, body in bodies.items() if body_id != BOARD}, layout)
    assert "(halldor)" in txt and "(halldor)" not in without, "the directors were not rendered"

    assert _whimsy(txt) == _whimsy(without)
    indented = txt.replace(
        "\nNAME\n----------\nHeiðrós Halldórsson (halldor)\n",
        "\n    NAME\n    ----------\n    Heiðrós Halldórsson (halldor)\n",
    )
    assert _whimsy(indented) != _whimsy(without), "the scans modelled here read an indented table"


async def test_a_take_over_applied_again_after_the_office_ended_leaves_it_ended(files) -> None:
    """The decision took the committee over already; carried out again once a later meeting has ended
    the office, it would found the office afresh and drop the history the body carries."""
    bodies, _ = await _read(files)
    changes.terminate(bodies, project="arbustum", on=MEETING)
    changes.take_over(bodies, office="arbustum", name="Arbustum", holder="newchair", on=MEETING)
    changes.terminate_office(bodies, office="arbustum", on="2026-12-16")

    assert changes.take_over(bodies, office="arbustum", name="Arbustum", holder="newchair", on=MEETING) is False

    office = bodies["arbustum"]
    assert (office.current, office.office_since) == (False, MEETING)


async def test_section_1_reads_a_yaml_whose_sections_are_empty_as_naming_no_ids(files) -> None:
    """`:cttees:` written with nothing under it is null, not an empty mapping; the ids are then the slugs."""
    from app.committee_info_file.model import CommitteeInfoYaml

    ci_text = await files.parse_txt()
    hollow = CommitteeInfoYaml(data={":cttees": None, ":tlps": None})

    assert committee_info.section_1(ci_text, hollow) == committee_info.section_1(ci_text)


async def test_an_offices_advisory_committee_round_trips(files) -> None:
    """Section 3 lists an office's advisory committee under the office's name. Rendered as only a PMC's
    is, the block would leave the file at the first write of the roster of record."""
    from app.committee_info_file.sections import CommitteeMember, CommitteeMembership

    ci_text = await files.parse_txt()
    ci_text.membership.committees.append(
        CommitteeMembership(
            name="Treasurer",
            established="est. 03/2010",
            members=[CommitteeMember(name="Jessica Orn", email="jorn@apache.org", added="2010-03-01")],
        )
    )
    output = io.StringIO()
    CommitteeInfoSerializer(ci_text).serialize(output)
    files.path.write_text(output.getvalue(), encoding="utf-8")

    bodies, layout = await _read(files)

    assert bodies["treasurer"].members() == ["jorn"]
    assert rendering.render_txt(bodies, layout) == files.path.read_text(encoding="utf-8")


async def test_an_office_known_by_an_alias_is_one_body_with_the_yaml_entry_of_that_id(files) -> None:
    """As Responsible AI is: committee-info.yaml keeps it as `rai`, which its name does not slugify to. Read under
    its name's slug, the office was one body, and the yaml entry of `rai` another, a board committee nobody holds."""
    txt = files.path.read_text(encoding="utf-8")
    files.path.write_text(txt.replace("W3C Relations", "Responsible AI"), encoding="utf-8")
    yaml_text = files.yaml_path.read_text(encoding="utf-8")
    files.yaml_path.write_text(
        yaml_text.replace("  w3crelations:\n    :name: W3C Relations", "  rai:\n    :name: Responsible AI"),
        encoding="utf-8",
    )

    bodies, _ = await _read(files)

    named = sorted((body.id, body.kind) for body in bodies.values() if body.name == "Responsible AI")
    assert named == [("rai", Kind.ADDITIONAL_OFFICE)]
    assert bodies["rai"].holder == "eberzins"
