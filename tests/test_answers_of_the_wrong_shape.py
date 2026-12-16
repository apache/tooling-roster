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
"""An answer of the directory or of the board records feed that is not the shape its route writes is refused, and the
refusal - which the log holds - says where it is wrong, not what it held (`app.shape`)."""

from __future__ import annotations

import pytest
from asfauthz.quart.service_http import UnavailableError

from app.actions import board_record_client
from app.directory import client as directory


def test_the_directory_s_refusal_names_no_address() -> None:
    with pytest.raises(UnavailableError) as refused:
        directory._answered(directory._PEOPLE, [{"uid": "grace", "name": "Grace Example", "mail": [{"x": "g@e.org"}]}])

    assert "g@e.org" not in str(refused.value)
    assert "Grace Example" not in str(refused.value)
    assert "[0, 'mail', 0]" in str(refused.value)


def test_the_feed_s_refusal_names_nothing_it_was_given() -> None:
    keys = frozenset(board_record_client.Decision.model_fields)
    entry = dict.fromkeys(keys, "Resolved, that Grace Example <g@e.org> be appointed")

    with pytest.raises(UnavailableError) as refused:
        board_record_client._answered(board_record_client._DECISIONS, [entry], keys)

    assert "Grace Example" not in str(refused.value)
    assert "errors:" in str(refused.value)
