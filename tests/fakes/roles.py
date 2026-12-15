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
"""The roles the roster gives, held for a test: as `app.roster.roles.refresh` would leave them after reading the
directory and the roster's own bodies, which a test serves neither of."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.roster import roles

if TYPE_CHECKING:
    from collections.abc import Iterable

    import pytest


def holding(
    monkeypatch: pytest.MonkeyPatch,
    *,
    admins: Iterable[str] = (),
    secretaries: Iterable[str] = (),
    known: Iterable[str] = (),
) -> None:
    """`admins` and `secretaries` hold those roles, and each of them and `known` is known, until the test ends."""
    admins, secretaries = frozenset(admins), frozenset(secretaries)
    monkeypatch.setattr(
        roles, "_READ", roles._Read(admins=admins, secretaries=secretaries, known=admins | secretaries | set(known))
    )
