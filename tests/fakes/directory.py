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

"""The directory, faked on loopback for whoever asks it over HTTP: the routes its client asks, and nothing
else of it (`app.directory.client`). Its state is what those routes answer from - every account, as the client's own
model dumps it, and whether LDAP has been read - and it answers as the routes do (`app.directory.api`): every
account in uid order, 404 for a uid with no account, 503 for either before LDAP is read.

The accounts created, the members of each group and the status are kept as a case's seed has the routes answer
them, and answered so: the days of the accounts created narrowed to the period asked, a project no case asked
about as one LDAP does not have, and a group no case asked about 503."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any, ClassVar, Final

import pydantic
from aiohttp import web

from app.directory import client as directory
from tests.fakes.serving import Fake, json_answer

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tests.fakes.serving import Answer

EVERYONE: Final = "GET /api/directory/people"
CREATED: Final = "GET /api/directory/accounts-created"
STATUS: Final = "GET /api/directory/status"
GROUP: Final = "GET /api/directory/groups/{}/members"
PROJECT: Final = "GET /api/directory/projects/{}/members"
NOT_KEPT: Final = "the fake keeps no answer of the route for this group"

NOT_READ: Final = "the directory has not read LDAP yet"
"""What both routes answer with 503 before LDAP is read (`app.directory.people.NotReadError`)."""

_PERSON: Final = pydantic.TypeAdapter(directory.Person)


class DirectoryFake(Fake):
    service: ClassVar[str] = "directory"

    def __init__(self) -> None:
        super().__init__()
        self.people: dict[str, dict[str, Any]] = {}
        """Every account by uid, as `Person` dumps it, in no order that matters: the routes answer uid order."""
        self.read = True
        """Whether LDAP has been read: until then, the people's routes answer 503."""
        self.created: Answer | None = None
        """What the accounts created answered with no period asked."""
        self.groups: dict[str, Answer] = {}
        self.projects: dict[str, Answer] = {}
        self.status: Answer | None = None

    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/api/directory/people", self._everyone, name="people"),
            web.get("/api/directory/people/{uid}", self._one, name="person"),
            web.get("/api/directory/accounts-created", self._created, name="accounts-created"),
            web.get("/api/directory/groups/{cn}/members", self._group, name="group-members"),
            web.get("/api/directory/projects/{cn}/members", self._project, name="project-members"),
            web.get("/api/directory/status", self._status, name="status"),
            web.post("/api/directory/refresh", self._refresh, name="refresh"),
        ]

    async def _refresh(self, _request: web.Request) -> web.Response:
        """A reading over, of an LDAP the fake does not have: what it holds stays as it is."""
        return json_answer(200, None)

    async def _created(self, request: web.Request) -> web.Response:
        try:
            since = _day(request.query.get("since"), datetime.date.min)
            until = _day(request.query.get("until"), datetime.date.max)
        except ValueError as ex:
            return json_answer(400, {"error": str(ex)})
        if since > until:
            return json_answer(400, {"error": f"a period from {since} to {until} ends before it starts"})
        if self.created is None or self.created.body is None:
            return json_answer(200, None)
        if self.created.status != 200:
            return json_answer(self.created.status, self.created.body)
        days = self.created.body["days"]
        within = {uid: day for uid, day in days.items() if since <= datetime.date.fromisoformat(day) <= until}
        return json_answer(200, {**self.created.body, "days": within})

    async def _group(self, request: web.Request) -> web.Response:
        return _kept(self.groups.get(request.match_info["cn"]), 503, {"error": NOT_KEPT})

    async def _project(self, request: web.Request) -> web.Response:
        cn = request.match_info["cn"]
        return _kept(self.projects.get(cn), 404, {"error": f"no project group {cn}"})

    async def _status(self, _request: web.Request) -> web.Response:
        if self.status is None:
            return json_answer(503, {"error": "the directory's status was not recorded"})
        return json_answer(self.status.status, self.status.body)

    async def _everyone(self, _request: web.Request) -> web.Response:
        if not self.read:
            return json_answer(503, {"error": NOT_READ})
        return json_answer(200, [self.people[uid] for uid in sorted(self.people)])

    async def _one(self, request: web.Request) -> web.Response:
        if not self.read:
            return json_answer(503, {"error": NOT_READ})
        uid = request.match_info["uid"]
        if uid not in self.people:
            return json_answer(404, {"error": f"no account {uid}"})
        return json_answer(200, self.people[uid])

    def unavailable_answer(self, route: str) -> web.Response:
        return json_answer(503, {"error": NOT_READ})

    def loaded(self, answers: Mapping[str, Answer]) -> None:
        """From the answer of `GET /api/directory/people`. Taken in the reverse of its order, so that the order
        the fake answers in is its own and not one copied from the seed."""
        everyone = answers[EVERYONE]
        self.created = answers.get(CREATED)
        self.status = answers.get(STATUS)
        self.groups = _by_cn(answers, GROUP)
        self.projects = _by_cn(answers, PROJECT)
        if everyone.status == 503:
            self.not_read()
            return
        for person in reversed(everyone.body):
            self._put(person)

    def add(self, uid: str, name: str | None, other: str | None = None) -> None:
        """An account LDAP has, read: its name, and an address LDAP holds beside the one at apache.org. Its
        addresses are made as the directory makes them from LDAP: `<uid>@apache.org` first, and `other` after it
        where it is another."""
        own = f"{uid}@apache.org"
        mail = (own,) if other is None or other == own else (own, other)
        self._put(directory.Person(uid=uid, name=name, mail=mail).as_dict())

    def not_read(self) -> None:
        """LDAP configured and not read yet: nobody is known."""
        self.read = False
        self.people.clear()

    def _put(self, person: object) -> None:
        dumped = _PERSON.dump_python(_PERSON.validate_python(person), mode="json")
        self.people[dumped["uid"]] = dumped


def _by_cn(answers: Mapping[str, Answer], asked: str) -> dict[str, Answer]:
    """The answers of the requests `asked` names, `{}` standing for the cn, by cn."""
    prefix, suffix = asked.split("{}")
    return {
        request.removeprefix(prefix).removesuffix(suffix): answer
        for request, answer in answers.items()
        if request.startswith(prefix) and request.endswith(suffix)
    }


def _kept(answer: Answer | None, status: int, otherwise: object) -> web.Response:
    """`answer` as the route answered it, or `status` with `otherwise` where none is kept."""
    return json_answer(status, otherwise) if answer is None else json_answer(answer.status, answer.body)


def _day(text: str | None, unbounded: datetime.date) -> datetime.date:
    """As the route reads a day: `YYYY-MM-DD` and nothing else `date.fromisoformat` reads."""
    if text is None:
        return unbounded
    day = datetime.date.fromisoformat(text)
    if day.isoformat() != text:
        raise ValueError(f"{text!r} is not a day, YYYY-MM-DD")
    return day
