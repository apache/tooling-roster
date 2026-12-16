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

import pathlib

import pytest

from app import config

_URLS = (
    "agenda:\n  url: https://agenda.example\n"
    "directory:\n  url: https://directory.example\n"
    "board_records:\n  url: https://agenda.example\n"
)
"""What a configuration cannot leave out: where BAT core, the directory and the board records feed answer."""


def test_an_empty_config_file_is_refused_for_the_urls_it_cannot_leave_out(tmp_path: pathlib.Path):
    path = tmp_path / "config.yaml"
    path.write_text("")

    with pytest.raises(ValueError, match=r"(?s)agenda.*directory.*board_records"):
        config.load_app_config(path)


def test_the_urls_alone_are_every_default_besides(tmp_path: pathlib.Path):
    path = tmp_path / "config.yaml"
    path.write_text(_URLS)

    loaded = config.load_app_config(path)

    assert loaded.base.state_dir == "./state"
    assert (loaded.pubsub, loaded.roster.working_copy, loaded.roster.of_record) == (None, None, False)


def test_no_smtp_block_means_no_mail(tmp_path: pathlib.Path):
    path = tmp_path / "config.yaml"
    path.write_text("base:\n  dev_mode: true\n" + _URLS)

    loaded = config.load_app_config(path)

    assert loaded.smtp is None
    assert not loaded.is_smtp_configured()


def test_a_missing_config_file_is_an_error(tmp_path: pathlib.Path):
    with pytest.raises(RuntimeError, match="does not exist"):
        config.load_app_config(tmp_path / "absent.yaml")


def test_the_example_config_loads():
    loaded = config.load_app_config(pathlib.Path(__file__).parent.parent / "config.yaml.example")

    assert loaded.base.dev_mode is True
    assert loaded.smtp is None


def test_bat_is_linked_at_its_public_url_only_over_https():
    """Where readers reach BAT, apart from where the roster asks it, which may be a loopback address."""
    assert config.AgendaConfig(url="http://127.0.0.1:8080").public_url is None
    # `public_url:` with nothing after it, which YAML reads as null
    assert config.AgendaConfig(url="http://127.0.0.1:8080", public_url=None).public_url is None
    assert config.AgendaConfig(url="http://127.0.0.1:8080", public_url="https://agenda.apache.org/").public_url == (
        "https://agenda.apache.org"
    )
    for refused in ("http://127.0.0.1:8080", "https://agenda.apache.org/users"):
        with pytest.raises(ValueError):
            config.AgendaConfig(url="http://127.0.0.1:8080", public_url=refused)
    with pytest.raises(ValueError, match="not https: the roster's pages and mail"):
        config.AgendaConfig(url="http://127.0.0.1:8080", public_url="http://agenda.apache.org")


def test_the_flip_needs_section_2_gone():
    with pytest.raises(ValueError, match="reporting_section"):
        config.RosterConfig(of_record=True)
    assert config.RosterConfig(of_record=True, reporting_section=False).of_record


def test_the_roster_s_section_refuses_a_key_it_does_not_have():
    """`roster.url` is where BAT asks this process; here it would say the roster is elsewhere."""
    with pytest.raises(ValueError, match="url"):
        config.RosterConfig.model_validate({"url": "https://roster.example"})


def test_the_board_s_notices_need_where_readers_reach_bat(tmp_path: pathlib.Path):
    """A [NOTICE] to board@ links to BAT's page of the body: without `agenda.public_url` the link would be relative."""
    path = tmp_path / "config.yaml"
    path.write_text(_URLS + "roster:\n  board_notices: true\n")

    with pytest.raises(ValueError, match=r"agenda\.public_url"):
        config.load_app_config(path)

    path.write_text(
        "agenda:\n  url: https://agenda.example\n  public_url: https://agenda.example\n"
        "directory:\n  url: https://directory.example\n"
        "board_records:\n  url: https://agenda.example\n"
        "roster:\n  board_notices: true\n"
    )
    assert config.load_app_config(path).roster.board_notices
