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

"""Where the directory keeps a project's group in LDAP: the parent, a group's dn, and the dns a PMC's group
may have. The directory's own rule, which its modules and its client both read, so it imports nothing of
either."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Protocol

from app.slugs import slugify, slugify_committee

if TYPE_CHECKING:
    from collections.abc import Sequence

PROJECTS: Final[str] = "ou=project,ou=groups,dc=apache,dc=org"


def dn_of_project(cn: str) -> str:
    return f"cn={cn},{PROJECTS}"


class _Called(Protocol):
    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...


class Pmc(Protocol):
    """A body as `project_dns` reads it: its id, its name, and what it was called before. The roster's
    client's `Body` is one."""

    @property
    def id(self) -> str: ...

    @property
    def name(self) -> str: ...

    @property
    def former(self) -> Sequence[_Called]: ...


def name_cns(name: str) -> list[str]:
    """The cns a group named for `name` may have: aliases.yaml's id for it, where it has one, and the
    name's own slug. Not `slugify_committee` alone: once the roster has folded a rename into name lookup
    (`aliases.fold_previous_names`), it answers a name a body had with the slug of its name now - and the
    group LDAP still has under the old name is under the old name's slug."""
    return list(dict.fromkeys([slugify_committee(name), slugify(name, "")]))


def project_cns(body: Pmc) -> list[str]:
    """Where a PMC's group may be, most likely first: its name's, then each name it had - the name's and
    the id it had then, the latest first - then its id. LDAP's group is renamed by hand with the rest of
    the infrastructure rename, so for a while after the board renames a PMC its group still has the old
    name. An id need not be the slug of the name (committee-info.yaml's key), so both are tried. Each cn
    once, where it comes first. The directory's writes (`write._project`) and its readings (`drift`,
    `settle`, the consistency report) all look here, so that both find the same group where an old and a
    new one are both there."""
    cns = [
        slugify_committee(body.name),
        *(cn for former in reversed(body.former) for cn in (*name_cns(former.name), former.id)),
        body.id,
    ]
    return list(dict.fromkeys(cns))


def project_dns(body: Pmc) -> list[str]:
    """The dns of `project_cns`, in its order."""
    return [dn_of_project(cn) for cn in project_cns(body)]
