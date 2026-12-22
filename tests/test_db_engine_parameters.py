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

"""What a failed statement says of the values it was given (`app.db.engine.create_async_engine`): nothing. A row's
values can be a person's, and the error is logged, which /admin/server-log shows to admins."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
import sqlalchemy
import sqlalchemy.exc

from app.db import engine

if TYPE_CHECKING:
    import pathlib


async def test_a_failed_statement_names_no_value_it_was_given(tmp_path: pathlib.Path) -> None:
    made = await engine.create_async_engine(tmp_path / "test.db")
    try:
        async with made.begin() as connection:
            await connection.execute(sqlalchemy.text("CREATE TABLE person (name TEXT NOT NULL UNIQUE)"))
            await connection.execute(sqlalchemy.text("INSERT INTO person VALUES (:name)"), {"name": "Fay Example"})
        with pytest.raises(sqlalchemy.exc.IntegrityError) as refused:
            async with made.begin() as connection:
                await connection.execute(sqlalchemy.text("INSERT INTO person VALUES (:name)"), {"name": "Fay Example"})
    finally:
        await made.dispose()

    assert "Fay Example" not in str(refused.value)
    assert "hidden due to hide_parameters" in str(refused.value)
