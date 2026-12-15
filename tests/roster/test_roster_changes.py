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

"""The roster's change log replayed over the API (`app.roster.api.change_log`), in the shape BAT's client and the
directory read it (`app.roster.wire.Change`)."""

import pytest

from app.roster import service, wire
from app.roster.tables import RosterChange
from tests.fakes import roles


async def _log(*uids: str) -> list[int]:
    """A committer joining Arbustum per uid, as the roster logs it, and their ids."""
    rows = [
        RosterChange(body_id="arbustum", body_kind="pmc", body_name="Arbustum", change="committer-joined", uid=uid)
        for uid in uids
    ]
    await service.save_roster([], [], changes=rows)
    return [row.id or 0 for row in await service.get_roster_changes()][-len(uids) :]


@pytest.fixture
async def secretary(authenticated_client):
    return await authenticated_client("dle", roles="secretary")


async def test_the_log_is_served_after_a_cursor_in_order_with_its_keys_as_written(secretary) -> None:
    ids = await _log("first", "second", "third")

    log = await (await secretary.get(f"/api/roster/changes?after={ids[0]}")).get_json()

    assert [(entry["id"], entry["uid"]) for entry in log] == [(ids[1], "second"), (ids[2], "third")]
    assert {"body_id", "body_kind", "body_name"} <= set(log[0]), "not camel-cased"


async def test_a_read_is_no_longer_than_its_limit_or_the_most_one_read_answers(secretary, monkeypatch) -> None:
    ids = await _log("first", "second", "third")
    monkeypatch.setattr(wire, "CHANGES_PER_READ", 2)

    limited = await (await secretary.get(f"/api/roster/changes?after={ids[0] - 1}&limit=1")).get_json()
    capped = await (await secretary.get(f"/api/roster/changes?after={ids[0] - 1}&limit=50")).get_json()

    assert [entry["uid"] for entry in limited] == ["first"]
    assert [entry["uid"] for entry in capped] == ["first", "second"]


@pytest.mark.parametrize("query", ["after=-1", "after=1e3", "after=" + "9" * 19, "limit=0", "limit=x"])
async def test_a_cursor_or_limit_that_is_not_a_count_is_refused(secretary, query) -> None:
    assert (await secretary.get(f"/api/roster/changes?{query}")).status_code == 400


async def test_the_log_is_the_secretarys_and_an_admins_to_read(authenticated_client, monkeypatch) -> None:
    """halldor has an account, and holds neither role."""
    roles.holding(monkeypatch, known=["halldor"])
    director = await authenticated_client("halldor")
    admin = await authenticated_client("dle", roles="admin")

    assert (await director.get("/api/roster/changes")).status_code == 403
    assert (await admin.get("/api/roster/changes")).status_code == 200


async def test_what_the_route_answers_reads_as_the_wire_s_change(secretary) -> None:
    """What BAT's client and the directory read each entry as, and write back the same."""
    await _log("first", "second")

    served = await (await secretary.get("/api/roster/changes")).get_json()

    assert [wire.Change.model_validate(entry).document() for entry in served] == served
