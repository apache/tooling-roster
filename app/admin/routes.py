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

"""What an admin can look at: how the server is doing, and what the database holds."""

from __future__ import annotations

import asyncio
import datetime
import platform
import time
from typing import Final

import pydantic
import quart
import quart_schema
import sqlalchemy

from app import config, db, read_only
from app.db.models import DBBase
from app.roster import roles

from . import ADMIN, banner_page
from . import server_log as logs

_STARTED: Final = time.monotonic()
_STARTED_AT: Final = datetime.datetime.now(datetime.UTC)


class DataFilter(pydantic.BaseModel):
    page_size: int = pydantic.Field(default=100, ge=1, le=1000)
    offset: int = pydantic.Field(default=0, ge=0)


async def _database_revision() -> str | None:
    """The migration the database is at, as alembic recorded it."""
    async with db.session() as session:
        result = await session.execute(sqlalchemy.text("SELECT version_num FROM alembic_version"))
        return result.scalar_one_or_none()


@ADMIN.route("/server-status")
async def server_status() -> str:
    app_config = config.get()
    uptime = datetime.timedelta(seconds=int(time.monotonic() - _STARTED))
    return await quart.render_template(
        "server_status.html",
        rows=[
            ("Started", f"{_STARTED_AT:%Y-%m-%d %H:%M:%S %Z} ({uptime} ago)"),
            ("Python", platform.python_version()),
            ("Dev mode", "on" if app_config.base.dev_mode else "off"),
            ("Database", str(db.db_path())),
            ("Database revision", await _database_revision() or "none"),
            ("Outgoing mail", app_config.smtp.host if app_config.smtp is not None else "none - no smtp block"),
            ("Working copy", app_config.roster.working_copy or "none - no roster.working_copy"),
            ("Directory", app_config.directory.url),
            ("Board records", app_config.board_records.url),
            ("Secretary", f"{roles.secretaries_read()} read from the roster"),
            ("Read-only", banner_page.read_only_row(await read_only.state())),
            ("Writes under way", banner_page.writes_under_way()),
        ],
    )


BROWSABLE: Final[dict[str, tuple[str, ...]]] = {
    # not `detail`, which says why a publication or a change failed, and can name the uid it was for
    "feedconsumption": ("id", "consumer", "agenda_id", "sequence", "state", "ran_at"),
    "changecursor": ("consumer", "applied_through", "stopped_at", "at"),
    "rosterreading": ("id", "source", "at"),
    # not `gaps`, which say where a role's history is missing, by the people it is missing for
    "rosterhistorycoverage": ("id", "body_id", "role", "source", "covered_from", "covered_until"),
    # not `document` nor `layout`, which hold every person on the body and in the files
    "rosterbody": ("id", "kind", "current", "updated_at"),
    "rosterlayout": ("name", "read_at"),
    "systembanner": ("id", "message", "read_only", "set_by", "set_at"),
}
"""Each table an admin may browse, with the columns shown. Name no column holding personal data: a
name, an address, anything from a document."""

NOT_BROWSABLE: Final[frozenset[str]] = frozenset(
    # each names people throughout: who was invited and where to write to them, who joined or left what, who
    # held a role, and what committee-info said of each
    {"invitation", "rosterevent", "rosterchange", "rosterhistory", "rosterreadback"}
)
"""The tables deliberately kept out of the browser, because what they hold is the Secretary's."""


@ADMIN.route("/data")
@ADMIN.route("/data/<table_name>")
@quart_schema.validate_querystring(DataFilter)
async def data(query_args: DataFilter, table_name: str | None = None) -> str:
    """Browse the rows of the tables `BROWSABLE` lists, and only the columns it names for each.

    Opt-in rather than read from the metadata: Admin is the Tooling PMC and infra root, who do not
    read the roster, and a table read from the metadata would show a person's name and
    address the moment its model existed. tests/test_admin_data.py fails on a
    table that is in neither `BROWSABLE` nor `NOT_BROWSABLE`, so each new model is a decision."""
    tables = {table.name: table for table in DBBase.metadata.sorted_tables if table.name in BROWSABLE}
    if table_name is None:
        table_name = next(iter(tables), None)
    elif table_name not in tables:
        quart.abort(404, description=f"There is no table '{table_name}'")

    columns: list[str] = []
    records: list[dict[str, object]] = []
    if table_name is not None:
        table = tables[table_name]
        columns = list(BROWSABLE[table_name])
        statement = (
            sqlalchemy.select(*(table.c[name] for name in columns))
            .limit(query_args.page_size)
            .offset(query_args.offset)
        )
        async with db.session() as session:
            records = [dict(row._mapping) for row in await session.execute(statement)]

    return await quart.render_template(
        "data-browser.html",
        tables=list(tables),
        table_name=table_name,
        columns=columns,
        records=records,
    )


class LogFilter(pydantic.BaseModel):
    """What `/admin/server-log` shows: the entries of `level` or above whose message holds `q`, in pages of `size`,
    the newest first. Each is bounded, so no address asks for more than a page of 500."""

    level: logs.Level = "all"
    q: str = pydantic.Field("", max_length=200)
    page: int = pydantic.Field(1, ge=1, le=100_000)
    size: int = 100
    seen: int | None = pydantic.Field(None, ge=0, le=100_000_000)
    """How many entries matched when the reader began paging, which the Newer and Older links carry."""

    @pydantic.field_validator("size")
    @classmethod
    def _a_size_offered(cls, size: int) -> int:
        if size not in (50, 100, 500):
            raise ValueError("a page holds 50, 100 or 500 entries")
        return size


@ADMIN.route("/server-log")
@quart_schema.validate_querystring(LogFilter)
async def server_log(query_args: LogFilter) -> str:
    """The log and its rotated backups, filtered, then cut into pages (`app.admin.server_log`)."""
    logging_file = config.get().logging.file_path
    if logging_file is None:
        quart.abort(404)
    asked = logs.Query(query_args.level, query_args.q, query_args.page, query_args.size, query_args.seen)
    shown = await asyncio.to_thread(logs.page, logging_file, asked)
    return await quart.render_template("server_log.html", shown=shown, query=query_args)
