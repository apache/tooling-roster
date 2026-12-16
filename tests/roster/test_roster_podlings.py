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

"""The Incubator's podlings.xml as the roster reads it (`app.roster.podlings`): from its working copy, from a url,
and what the register says of each podling."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.roster.podlings import PodlingsParser

if TYPE_CHECKING:
    import pathlib

PODLINGS_URL = "https://incubator.apache.org/podlings.xml"


@pytest.fixture
def podlings_path(working_copy: pathlib.Path) -> pathlib.Path:
    return working_copy / "incubator" / "podlings.xml"


def _assert_only_current_podlings(podlings) -> None:
    by_id = {podling.id: podling for podling in podlings}

    # current podlings are included, graduated ones are not
    assert set(by_id) == {"foo", "bar"}

    foo = by_id["foo"]
    assert foo.name == "Foo"
    assert foo.status == "current"
    # the description whitespace the XML wraps is collapsed
    assert foo.description == "Foo is a framework for building data pipelines."


async def test_parse_returns_only_current_podlings(podlings_path: pathlib.Path) -> None:
    podlings = await PodlingsParser.parse(podlings_path)

    _assert_only_current_podlings(podlings)


async def test_parse_url_fetches_and_parses_the_given_url(podlings_path: pathlib.Path) -> None:
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.text = AsyncMock(return_value=podlings_path.read_text())

    response_cm = MagicMock()
    response_cm.__aenter__ = AsyncMock(return_value=response)
    response_cm.__aexit__ = AsyncMock(return_value=False)

    session = MagicMock()
    session.get = MagicMock(return_value=response_cm)

    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=False)

    with patch("app.roster.podlings.aiohttp.ClientSession", return_value=session_cm) as client_session:
        podlings = await PodlingsParser.parse_url(PODLINGS_URL)

    client_session.assert_called_once()
    session.get.assert_called_once_with(PODLINGS_URL)
    _assert_only_current_podlings(podlings)


async def test_parse_url_raises_for_an_http_error_response() -> None:
    response = MagicMock()
    response.raise_for_status = MagicMock(side_effect=RuntimeError("HTTP 404"))

    response_cm = MagicMock()
    response_cm.__aenter__ = AsyncMock(return_value=response)
    response_cm.__aexit__ = AsyncMock(return_value=False)

    session = MagicMock()
    session.get = MagicMock(return_value=response_cm)

    session_cm = MagicMock()
    session_cm.__aenter__ = AsyncMock(return_value=session)
    session_cm.__aexit__ = AsyncMock(return_value=False)

    with (
        patch("app.roster.podlings.aiohttp.ClientSession", return_value=session_cm),
        pytest.raises(RuntimeError),
    ):
        await PodlingsParser.parse_url(PODLINGS_URL)


def test_the_register_says_what_a_podling_was_filed_under_and_what_it_became() -> None:
    """podlings.xml writes `resourceAliases` with a space after the comma, and says what a podling
    became in `<resolution link>`."""
    data = """<podlings>
      <podling name="Lucene.NET" status="graduated" resource="lucene.net"
               resourceAliases="lucene-net, lucene-dot-net" startdate="2011-02-05" enddate="2012-08-15">
        <description>a port</description>
        <resolution url="http://lucenenet.apache.org/" />
      </podling>
      <podling name="Amber" status="graduated" resource="amber" resourceAliases="oltu">
        <description>OAuth</description>
        <resolution link="Oltu" url="http://oltu.apache.org" />
      </podling>
    </podlings>"""

    lucene, amber = PodlingsParser._parse(data, incubating_only=False)

    assert lucene.aliases == ("lucene-net", "lucene-dot-net")
    assert lucene.resolution is None
    assert amber.resolution == "Oltu"
