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

"""A service on loopback, for a client asked over HTTP: BAT's own routes (`serving`), a service that answers
what it is given (`answering`), a fake of a service that answers what a committed seed says its real route
answered (`Fake`), and a url that nothing answers at (`nowhere`).

A seed is one JSON file for each case, `seeds/<service>/<case>.json`: what the real routes answered for the
requests the case asks (`tests/fakes/cases.py`), and nothing else. `tests/fakes/test_contract.py` checks it
against the real route and against the fake, and records it again with `RECORD`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import pathlib
import socket
from typing import TYPE_CHECKING, Any, ClassVar, Self

import aiohttp
import yarl
from aiohttp import web
from aiohttp.test_utils import TestServer

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Mapping

    from werkzeug.exceptions import HTTPException

    type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]

SEEDS = pathlib.Path(__file__).resolve().parent / "seeds"

RECORD = "make container-pytest ARGS='tests/fakes --record-seeds'"
"""The command that records every seed again from the real routes."""

REFUSED = "You need to be logged in to access this endpoint."
"""What BAT's `/api` answers a request with no session, as text (`asfauthz.quart.api.answer_not_authorized`)."""


def nowhere() -> str:
    """A url on loopback that nothing answers at: a connection to it is refused."""
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{unused.getsockname()[1]}"


@contextlib.asynccontextmanager
async def _served(app: web.Application) -> AsyncIterator[str]:
    server = TestServer(app, host="127.0.0.1")
    await server.start_server()
    try:
        yield f"http://127.0.0.1:{server.port}"
    finally:
        await server.close()


@dataclasses.dataclass
class Served:
    url: str
    asked: list[str] = dataclasses.field(default_factory=list)
    """Each request's method and path, as it came: a call answered in process asks nothing here."""


@contextlib.asynccontextmanager
async def serving(client: Any, *, authorization: bool = True) -> AsyncIterator[Served]:
    """The running test app at a url on loopback, as a service will be in a process of its own: each request
    is handed to the app through `client`, a Quart test client, with the session that client holds - signed
    in, or none - and answered with the app's status, type and body. Its routes are BAT's own, and so is
    what guards them (`asfauthz.quart.api.check_authorization`). The request's `Authorization` header is handed on too,
    the JWT a client presents (`asfauthz.quart.service_callers`), but where `authorization` is False: a test of what a
    session alone is let in to."""
    served = Served("")

    async def forward(request: web.Request) -> web.StreamResponse:
        served.asked.append(f"{request.method} {request.raw_path}")
        headers = {"Accept": "application/json"}
        if authorization and "Authorization" in request.headers:
            headers["Authorization"] = request.headers["Authorization"]
        answer = await client.open(request.raw_path, method=request.method, headers=headers)
        return web.Response(
            status=answer.status_code,
            body=await answer.get_data(),
            headers={"Content-Type": answer.headers.get("Content-Type", "text/plain")},
        )

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", forward)
    async with _served(app) as url:
        served.url = url
        yield served


@contextlib.asynccontextmanager
async def answering(answers: dict[str, tuple[int, object]]) -> AsyncIterator[str]:
    """A service on loopback that answers each path with its status and JSON, whatever the query, and its url."""
    other = web.Application()
    for path, (status, answer) in answers.items():

        async def answered(_request: web.Request, status: int = status, answer: object = answer) -> web.StreamResponse:
            return web.json_response(answer, status=status)

        other.router.add_get(path, answered)
    async with _served(other) as url:
        yield url


# --- seeds ----------------------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True, eq=False)
class Answer:
    """What a route answered one request: its status, its `Content-Type`, and its body - parsed, where it is
    JSON, so that two answers compare as JSON and not as the bytes one encoder wrote. As JSON, and not as
    Python, which takes `1`, `1.0` and `true` for one value: a client's model may not."""

    status: int
    type: str
    body: Any

    def _compared(self) -> tuple[int, str, str]:
        return self.status, self.type, json.dumps(self.body, sort_keys=True)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Answer) and self._compared() == other._compared()

    def __hash__(self) -> int:
        return hash(self._compared())


async def ask(url: str, asked: str, authorization: str | None = None) -> Answer:
    """`asked` - `GET /api/...?q`, as a seed writes it - of the service at `url`, with a plain request rather
    than a client's, which would answer what it made of the answer; with `authorization` as its header, where
    given."""
    method, path = asked.split(" ", 1)
    headers = {"Accept": "application/json"} | ({} if authorization is None else {"Authorization": authorization})
    async with (
        aiohttp.ClientSession() as session,
        session.request(method, yarl.URL(url + path, encoded=True), headers=headers, allow_redirects=False) as answer,
    ):
        content_type = answer.headers.get("Content-Type", "")
        body = await answer.read()
    parsed = json.loads(body) if content_type.startswith("application/json") else body.decode("utf-8")
    return Answer(answer.status, content_type, parsed)


def seed_of(service: str, case: str) -> pathlib.Path:
    return SEEDS / service / f"{case}.json"


def read_seed(service: str, case: str) -> dict[str, Answer]:
    """The seed of a case: each request it asks, in its order, with the answer recorded for it."""
    entries = json.loads(seed_of(service, case).read_text(encoding="utf-8"))
    return {entry.pop("ask"): Answer(**entry) for entry in entries}


def json_answer(status: int, body: object) -> web.Response:
    """`body` as JSON, with the `Content-Type` BAT's routes answer it with."""
    return web.Response(status=status, body=json.dumps(body).encode("utf-8"), content_type="application/json")


def plain_answer(error: HTTPException) -> web.Response:
    """`error` as BAT's `/api` answers an `abort`: its status, and its name and description as text
    (`asfauthz.quart.api.answer_http_exception`)."""
    return web.Response(status=error.code or 500, text=str(error), content_type="text/plain", charset="utf-8")


class Fake:
    """A service on loopback that answers only the routes its subclass names (`routes`), from state it takes
    from a seed (`load`) and that a test can change. Any other path is 404, which a client reads as a route
    its service does not have. Started and closed as a context manager.

    Each route is named, and a test can make one route - or every route, for None - answer otherwise:
    `refuse`, `unavailable`, or any status and body (`answer`)."""

    service: ClassVar[str]

    def __init__(self) -> None:
        self.url = ""
        self.asked: list[str] = []
        """Each request's method and path, as it came."""
        self.reached: list[str | None] = []
        """The name of the route each request reached, or None for a path that is none of them."""
        self._instead: dict[str | None, Callable[[str], web.Response]] = {}
        self._stack = contextlib.AsyncExitStack()

    def routes(self) -> list[web.RouteDef]:
        raise NotImplementedError

    def loaded(self, answers: Mapping[str, Answer]) -> None:
        """Take the state from the answers of a seed."""
        raise NotImplementedError

    def unavailable_answer(self, route: str) -> web.Response:
        """What `route` answers with 503, in the route's own words."""
        raise NotImplementedError

    @property
    def route_names(self) -> set[str]:
        return {route.kwargs["name"] for route in self.routes()}

    async def __aenter__(self) -> Self:
        @web.middleware
        async def answer_instead(request: web.Request, handler: Handler) -> web.StreamResponse:
            resource = request.match_info.route.resource
            name = resource.name if resource is not None else None
            self.asked.append(f"{request.method} {request.raw_path}")
            self.reached.append(name)
            instead = self._instead.get(name, self._instead.get(None)) if name is not None else None
            return instead(name) if instead is not None else await handler(request)

        app = web.Application(middlewares=[answer_instead])
        app.router.add_routes(self.routes())
        self.url = await self._stack.enter_async_context(_served(app))
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self._stack.aclose()

    def load(self, case: str) -> None:
        """Take the state from the seed of `case`. A seed every answer of which is a refusal was asked with no
        session, and the fake refuses every route."""
        answers = read_seed(self.service, case)
        statuses = {answer.status for answer in answers.values()}
        if statuses in ({401}, {403}):
            self.refuse(statuses.pop())
            return
        self.loaded(answers)

    def refuse(self, status: int = 403, route: str | None = None) -> None:
        """Answer `route`, or every route, as BAT's `/api` answers a request it refuses."""
        self._instead[route] = lambda _route: web.Response(status=status, text=REFUSED)

    def unavailable(self, route: str | None = None) -> None:
        """Answer `route`, or every route, 503 with the route's own message."""
        self._instead[route] = self.unavailable_answer

    def answer(self, route: str | None, status: int, body: object) -> None:
        """Answer `route`, or every route, with `status` and `body` as JSON: a shape the route would not
        write, for a client's test of what it makes of one."""
        self._instead[route] = lambda _route: json_answer(status, body)
