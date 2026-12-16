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
"""The roster with no working copy (`roster.working_copy` unset, as in the suite's own configuration): what reads its
files answers 503, and says why, rather than 500 (`roster_working_copy.Nowhere`, `app.api`)."""

from __future__ import annotations

from typing import Any

from app.actions import board_record_client


async def test_the_record_s_first_read_answers_that_there_is_no_working_copy(authenticated_client, monkeypatch) -> None:
    async def nothing_published(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(board_record_client, "publications", nothing_published)
    client = await authenticated_client("eve", "admin")

    for path in ("/api/roster/record", "/api/roster/record/arbustum", "/api/roster/bodies"):
        response = await client.get(path)
        assert response.status_code == 503, path
    record = await client.get("/api/roster/record")
    assert "roster.working_copy is not set" in await record.get_data(as_text=True)
