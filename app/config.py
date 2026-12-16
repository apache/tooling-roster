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
"""The configuration: defaults here, overrides in config.yaml (written by Puppet in production)."""

from __future__ import annotations

import pathlib
from typing import TYPE_CHECKING, cast

import pydantic

if TYPE_CHECKING:
    from asfquart.base import QuartApp


class BaseConfig(pydantic.BaseModel):
    state_dir: str = "./state"
    """The state directory to store persistent data, including the sqlite database."""

    public_url: str = ""
    """The externally reachable base URL of this instance. Empty yields site-relative links. A [NOTICE] the roster
    sends links to BAT's page of the committee instead (`agenda.public_url`)."""

    dev_mode: bool = False
    """Whether the instance runs in dev mode: a banner on every page says it is not connected to
    production data."""

    csp_report_only: bool = False
    """Send the Content Security Policy as `Content-Security-Policy-Report-Only`, so the browser
    blocks nothing and logs what it would have blocked to its own console (see
    `asfauthz.quart.security_headers`). A way back for an operator whose instance the policy breaks, not a
    setting to leave on."""

    @property
    def state_dir_path(self) -> pathlib.Path:
        return pathlib.Path(self.state_dir)


class DBConfig(pydantic.BaseModel):
    sqlite_db_file: str = "roster.db"
    """The filename of the sqlite database file, in the state directory."""


class ServerConfig(pydantic.BaseModel):
    # The default a containerised app needs: bound to the loopback of its own namespace it
    # would be reachable from nothing, including the port publishing it. What it is exposed
    # to is decided by what publishes the port, not here. Operators override it in config.yaml.
    host: str = "0.0.0.0"  # noqa: S104
    port: int = 8080
    certfile: str | None = None
    keyfile: str | None = None
    access_log: str = "-"
    error_log: str = "-"

    @property
    def bind(self) -> str:
        return f"{self.host}:{self.port}"

    @property
    def bind_url(self) -> str:
        protocol = "http" if self.keyfile is None else "https"
        return f"{protocol}://{self.host}:{self.port}"


class LoggingConfig(pydantic.BaseModel):
    debug: bool | list[str] = False
    file: str | None = "roster.log"

    @property
    def file_path(self) -> pathlib.Path | None:
        return pathlib.Path(self.file) if self.file is not None else None


class SMTPConfig(pydantic.BaseModel):
    """Where outgoing mail goes.

    No default host: an instance that says nothing about mail sends none, rather than reaching
    for the Foundation's relay because nobody said not to. See `AppConfig.smtp`.
    """

    host: str
    port: int = 587


class PubSubConfig(pydantic.BaseModel):
    """The ASF's pubsub, where the roster hears the board records feed, its own changes and svn's commits to its
    files (`app.tasks`), and where it announces its changes."""

    url: str
    user: str
    passwd: str
    publish_url: str | None = None
    """Where the roster announces its changes, on its `roster` topic (`app.roster.change_feed.announce`), or None to
    wake only the consumers in this process. Publishing needs Infra to grant this account the topic, which
    subscribing does not."""


class SVNConfig(pydantic.BaseModel):
    """Who the roster commits committee-info as (`app.roster_working_copy`). An update uses the svn credentials of
    the user the service runs as."""

    user: str = "agendasvn"
    passwd: str = ""
    http_max_connections: int = 8
    """How many connections svn/svnmucc may open in parallel for one operation. The client's own
    built-in default is 4. See ``_fill_args`` in app/svn.py."""


class ServiceConfig(pydantic.BaseModel):
    """A service the roster asks, or that asks it, by where it answers."""

    url: str
    """Where the service answers over HTTP, `https://host[:port]` with no path. Each request presents a JWT
    signed as the calling service, and the roster checks a caller's keys at this url too
    (`asfauthz.quart.service_callers`). Plain `http` only to a loopback address (`127.0.0.1`, `[::1]`), for
    development and tests: elsewhere only TLS proves who answers (`asfauthz.quart.service_settings.origin`)."""

    @pydantic.field_validator("url")
    @classmethod
    def _an_origin(cls, url: str) -> str:
        from asfauthz.quart.service_settings import origin  # see setup_app_config, on importing it here

        return origin(url)


class PublicServiceConfig(ServiceConfig):
    """A service with pages of its own, which the roster's pages and mail link to."""

    public_url: str | None = None
    """Where readers reach the service, `https://host` - not `url`, which is where this service asks it and may be a
    loopback address. None, and nothing links there."""

    @pydantic.field_validator("public_url")
    @classmethod
    def _an_https_origin(cls, url: str | None) -> str | None:
        from asfauthz.quart.service_settings import origin  # see setup_app_config, on importing it here

        if url is None:
            return None
        checked = origin(url)
        if not checked.startswith("https://"):
            raise ValueError(f"{url!r} is not https: the roster's pages and mail link to it")
        return checked


class AgendaConfig(PublicServiceConfig):
    """BAT core. A [NOTICE] links to BAT's page of the committee at its `public_url` (`app.roster.notices`), and a
    body's history to its page of a board meeting; without one, the link is site-relative, and the history's is not
    drawn."""


class DirectoryConfig(PublicServiceConfig):
    """The directory. The roster's page of a person links to the directory's page of them at its `public_url`, for
    the account's LDAP groups; without one, it says where without a link."""


class RosterConfig(pydantic.BaseModel):
    """The roster's own settings. Each of `of_record`, `reporting_section` and `board_notices` must say the same in BAT
    as here: BAT reads them for the roster too (docs/roster.md, "How it runs"). A key it does not have is an error, not
    ignored: `url` is BAT's, where BAT asks this process, and set here it would say the roster is elsewhere."""

    model_config = pydantic.ConfigDict(extra="forbid")

    working_copy: str | None = None
    """Where the roster finds its files: a directory laid out as BAT's data directory,
    `committers/board/committee-info.txt` and `.yaml`, and `incubator/podlings.xml`, each a working copy the
    deployment checks out (`app.roster_working_copy`). None, and the roster has no files: what reads them answers
    as for files it cannot read, and nothing is committed (`app.roster_working_copy.Nowhere`)."""

    reporting_section: bool = True
    """Whether committee-info.txt still carries section 2 - the reporting schedule and the next-month
    list. While it does, BAT reads and writes them there. Off, they are BAT's, and the roster renders the file
    without section 2. Turned off on a day announced to the section's readers, since it changes what
    committee-info.txt says."""

    of_record: bool = False
    """Whether the roster record is the thing of record, and committee-info.txt and .yaml are rendered
    from it. Off, the files are, and the record is kept beside them and checked against them daily.

    On, the roster is the files' one writer: it commits what it renders from the feed and the write API, and
    reads back an edit Whimsy or a person made round it before each write. Turned on once the record renders the
    files byte for byte over their history - docs/roster.md, "The flip" - and only once section 2 has left the
    file: the roster would otherwise render a section it does not own."""

    board_notices: bool = False
    """Whether the roster tells board@ and the PMC's private list of each PMC member added or dropped, with
    a [NOTICE] (`app.roster.notices`). Off, Whimsy does, from every commit of committee-info.txt
    (tools/pubsub-ci-email.rb); turned on as Whimsy's stops, or board@ hears of each change twice."""

    @pydantic.model_validator(mode="after")
    def _section_2_leaves_before_the_flip(self) -> RosterConfig:
        if self.of_record and self.reporting_section:
            raise ValueError(
                "roster.of_record needs roster.reporting_section off: section 2 is BAT's, not the roster's"
            )
        return self


class AppConfig(pydantic.BaseModel):
    # an error names the field and why, not the value: a url may hold a password, and the error reaches the log
    model_config = pydantic.ConfigDict(hide_input_in_errors=True)

    base: BaseConfig = BaseConfig()
    db: DBConfig = DBConfig()
    server: ServerConfig = ServerConfig()
    smtp: SMTPConfig | None = None
    """where outgoing mail goes, or None to send none

    Absent rather than defaulted: in BAT the default was once the Foundation's own relay, so
    every instance that had not been told otherwise - a fresh checkout, the end-to-end harness,
    a preview - addressed real mail to real people. Here the mail goes to the people on the
    roster, which is a worse place to make that mistake."""
    logging: LoggingConfig = LoggingConfig()
    pubsub: PubSubConfig | None = None
    svn: SVNConfig = SVNConfig()
    roster: RosterConfig = RosterConfig()
    agenda: AgendaConfig
    """Where BAT core answers: its keys are read there to check the JWTs it signs."""
    directory: DirectoryConfig
    """Where the directory answers: the roster reads the people it names, its admins and the accounts there
    (`app.directory.client`), and checks the JWTs it signs against its keys."""
    board_records: ServiceConfig
    """Where the board records feed answers: the roster reads the board's decisions there
    (`app.actions.board_record_client`)."""

    @pydantic.model_validator(mode="after")
    def _a_notice_links_to_bat(self) -> AppConfig:
        if self.roster.board_notices and self.agenda.public_url is None:
            raise ValueError("roster.board_notices needs agenda.public_url: a [NOTICE] links to BAT's page of the body")
        return self

    def is_smtp_configured(self) -> bool:
        return self.smtp is not None

    def is_pubsub_configured(self) -> bool:
        return self.pubsub is not None

    # What the shared modules read of a service's configuration (`asfauthz.quart.service_settings.Settings`). This
    # process is the roster, and runs nothing but the roster.

    def runs_here(self, module: str) -> bool:
        del module  # every module of this process is the roster's
        return True

    def identity_of(self, module: str) -> str:
        del module  # every module of this process is the roster's
        return self.identity

    @property
    def identity(self) -> str:
        from asfauthz.service_identity import names

        return names.ROSTER

    def hosted(self) -> list[str]:
        return [self.identity]

    def service_url(self, section: str) -> str | None:
        """Where BAT core (`agenda`), the directory or the board records feed answer; None for any other service,
        which the roster does not ask."""
        return {
            "agenda": self.agenda.url,
            "directory": self.directory.url,
            "board_records": self.board_records.url,
        }.get(section)

    @property
    def state_dir_path(self) -> pathlib.Path:
        return self.base.state_dir_path

    @property
    def public_url(self) -> str:
        return self.base.public_url


def load_app_config(cfg_path: pathlib.Path) -> AppConfig:
    import yaml

    if not cfg_path.exists():
        raise RuntimeError(f"Config file {cfg_path} does not exist")

    return AppConfig.model_validate(yaml.safe_load(cfg_path.read_text()) or {})


# `asfauthz.quart.service_settings` is imported inside each function that uses it, not at the top, in the style of
# BAT's app/config.py. The service's start script runs this file as a script (`python3 app/config.py --bind`), which
# reads it on every load: the urls it cannot leave out go through `ServiceConfig.url`.
def setup_app_config(quart_app: QuartApp, app_config: AppConfig) -> None:
    from asfauthz.quart import service_settings

    quart_app.extensions[service_settings.EXTENSION] = app_config


def get() -> AppConfig:
    from asfauthz.quart import service_settings

    return cast("AppConfig", service_settings.get())


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser()
    parser.add_argument("--bind", action="store_true")
    parser.add_argument("--access-log", action="store_true")
    parser.add_argument("--error-log", action="store_true")
    parser.add_argument("--pid-file", action="store_true")
    args = parser.parse_args(sys.argv[1:])

    config = load_app_config(pathlib.Path("config.yaml"))
    if args.bind:
        print(config.server.bind)
    if args.access_log:
        print(config.server.access_log)
    if args.error_log:
        print(config.server.error_log)
    if args.pid_file:
        print(config.base.state_dir_path / "roster.pid")
