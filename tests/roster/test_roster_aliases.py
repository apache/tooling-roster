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

"""The roster's alias table (`app.roster.api.aliases`, `GET /api/roster/aliases`), which BAT and the directory
read in place of a copy of aliases.yaml."""

from __future__ import annotations

import pathlib

import yaml

_FILE = pathlib.Path(__file__).parents[2] / "app" / "models" / "data" / "aliases.yaml"


async def test_the_table_is_read_without_signing_in_and_is_aliases_yaml(running_app) -> None:
    """A service reads it at startup, before anybody signs in to anything; each id keeps its name or its list."""
    response = await running_app.test_client().get("/api/roster/aliases")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=3600"
    assert await response.get_json() == yaml.safe_load(_FILE.read_text())


async def test_an_id_that_is_not_the_slug_of_its_name_is_in_the_table(running_app) -> None:
    """The entry a reader cannot work out for itself, and the reason the table is served at all."""
    table = await (await running_app.test_client().get("/api/roster/aliases")).get_json()

    assert table["offices"]["rai"] == ["Responsible AI", "Responsible AI Advisory Committee"]
    assert table["committees"]["publicaffairs"] == ["Public Affairs", "Public Policy"]
