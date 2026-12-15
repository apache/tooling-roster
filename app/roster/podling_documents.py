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

"""A podling as `GET /api/roster/podlings` writes it, in the shape a reader outside the roster reads it
(`roster_client.podlings`, which re-exports these).

A module of its own because the minutes reading reads these: a podling is keyed by its id, its name and
its `former` ids, and a podling that renamed is folded from `renamed`. A change here can change what
a resolution is read to say, so the reader watches this file (`minutes_reindex.READER_PATHS`), and not
the whole client, whose other calls do not.
"""

from __future__ import annotations

import pydantic


class Rename(pydantic.BaseModel):
    """What a podling that renamed goes by now, and every other name and id it was filed under."""

    model_config = pydantic.ConfigDict(frozen=True, extra="ignore")

    name: str
    former: tuple[str, ...]


class Podling(pydantic.BaseModel):
    """One podling of the Incubator's register, as `GET /api/roster/podlings` writes it. `aliases` are the
    ids it was filed under before - the document's `former`. `renamed` is there for a podling that renamed:
    what a reader folds into name lookup."""

    model_config = pydantic.ConfigDict(frozen=True, extra="ignore", populate_by_name=True)

    id: str
    name: str
    status: str
    ended: str | None = None
    aliases: tuple[str, ...] = pydantic.Field(default=(), alias="former")
    description: str = ""
    """What the podling is, as the register describes it; the document leaves an empty one out."""
    renamed: Rename | None = None
