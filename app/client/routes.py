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

"""The pages, and the dev-only route the end-to-end suite signs in with."""

from __future__ import annotations

import dataclasses
import functools
from typing import TYPE_CHECKING, Any, Final

import markdown
import quart
from asfauthz.quart.access import require_role
from asfauthz.quart.session import UserSession, require_authorized
from asfquart import session as asf_session

from app import access, config
from app.models.role import DOCUMENTATION_ROLES, READBACK_ROLES, Role

from . import CLIENT, bodies, orgchart

if TYPE_CHECKING:
    import werkzeug.wrappers

_MARKDOWN_DIR: Final = "app/md"


def _e2e_only(func):
    """A route for the Playwright suite alone: 404 unless ROSTER_E2E says otherwise."""

    @functools.wraps(func)
    async def wrapper(*args, **kwargs) -> Any:
        if not access.e2e_enabled():
            quart.abort(404)
        return await func(*args, **kwargs)

    return wrapper


@CLIENT.route("/e2e/login/<uid>")
@_e2e_only
async def e2e_login(uid: str) -> werkzeug.wrappers.Response:
    """Mint an asfquart session for `uid` without going through ASF OAuth.

    `?roles=secretary,admin` grants those roles to this session alone. They are kept in the
    session's own metadata rather than on anything shared, so one login cannot leak a role into
    the next one - which BAT's test login, granting onto a shared roster, did. A name that is not
    a role the roster does not give is ignored (`access.roles`).
    """
    roles = [name.strip() for name in quart.request.args.get("roles", "").split(",") if name.strip()]
    asf_session.write(
        {
            "uid": uid,
            # not the uid, so that a page showing the reader's name is caught showing it
            "fullname": f"Named {uid}",
            "email": f"{uid}@example.org",
            "isMember": True,
            "isChair": False,
            "isRoot": False,
            "pmcs": [],
            "projects": [],
            "metadata": {access.E2E_ROLES_KEY: roles},
        }
    )
    return quart.redirect(quart.url_for("client.home"))


@CLIENT.route("/")
async def home() -> tuple[str, int]:
    """Every current body, by kind, each linking to its page - for whoever the roster's routes answer the record: an
    ASF member, a PMC chair or root (`require_authorized`, AGENTS.md). Somebody signed out is offered a sign-in, and
    somebody else signed in is told why there is nothing (403). 503 where the record cannot be read yet."""
    if await access.current_user() is None:
        return await quart.render_template("home.html", svelte_page="home"), 200
    if not (await UserSession.create()).is_authorized:
        return await quart.render_template("home.html", svelte_page="home", unauthorized=True), 403
    try:
        groups = await bodies.current()
    except bodies.UnreadableError as error:
        return await quart.render_template("home.html", svelte_page="home", unreadable=str(error)), 503
    return await quart.render_template("home.html", svelte_page="home", groups=groups), 200


@CLIENT.route("/people/<uid>")
@require_authorized
async def person(uid: str) -> str:
    """What the roster records of one person: the bodies they are on now, which its island asks the roster's route
    for, and where the directory shows their LDAP groups. For whoever the routes answer (`require_authorized`). 404
    for a uid neither the record nor the directory knows, 503 where that cannot be said."""
    try:
        somebody = await bodies.somebody(uid, lambda body_id: quart.url_for("client.body", body_id=body_id))
    except bodies.UnreadableError as error:
        quart.abort(503, description=f"The roster cannot say who this is just now: {error}")
    if somebody is None:
        quart.abort(404)
    directory_at = config.get().directory.public_url
    return await quart.render_template(
        "person.html",
        svelte_page="person",
        somebody=somebody,
        directory_people=f"{directory_at}/people/" if directory_at else "",
    )


@CLIENT.route("/bodies/<body_id>")
@require_authorized
async def body(body_id: str) -> str:
    """One body: who holds its seat, its facts, and its lists and its history, which its islands ask the roster's
    routes for - the page BAT's pages link to (`roster.public_url` in BAT). For whoever the routes answer: an ASF
    member, a PMC chair or root (`require_authorized`). 404 for a body the record does not hold, 503 where the record
    cannot be read yet."""
    user = await access.user_or_abort()
    try:
        page = await bodies.page(body_id, reader=user.uid, may_run=user.has_any_role((Role.SECRETARY, Role.ADMIN)))
    except bodies.UnreadableError as error:
        quart.abort(503, description=f"The roster cannot read its record just now: {error}")
    if page is None:
        quart.abort(404)
    agenda_at = config.get().agenda.public_url or ""
    return await quart.render_template("body.html", svelte_page="body", page=page, agenda_at=agenda_at)


@CLIENT.route("/orgchart")
async def org_chart() -> tuple[str, int, dict[str, str]]:
    """The org chart, for anybody, signed in or not, as `GET /api/roster/orgchart` is. Before the record is first read
    there is no chart, and the page says so with a 503 nobody keeps, as the chart's route answers.

    A reader who is not signed in gets a page a shared cache may keep for a few minutes, as it may keep the chart's
    route. A signed-in reader's page names them in its sidebar, so no shared cache keeps it. The PMCs are linked to
    the roster's home page for whoever it lists them to (`require_authorized`), and to projects.apache.org for
    everybody else, who can open it."""
    signed_in = await access.current_user() is not None
    drawn = await orgchart.page(lambda body_id: quart.url_for("client.body", body_id=body_id))
    if drawn is None:
        page = await quart.render_template("orgchart.html", drawn=None)
        return page, 503, {"Cache-Control": "no-store", "Retry-After": "300"}
    listed_home = signed_in and (await UserSession.create()).is_authorized
    page = await quart.render_template("orgchart.html", drawn=drawn, listed_home=listed_home)
    cache = "private, max-age=300" if signed_in else "public, max-age=300"
    return page, 200, {"Cache-Control": cache, "Vary": "Cookie"}


@CLIENT.route("/readbacks")
@require_role(*READBACK_ROLES, to="read what the roster read back from committee-info")
async def readbacks() -> str:
    """What the roster read back from committee-info that only the board decides, and the decision it found for each
    (`app.roster.readback`), which the page's island asks `GET /api/roster/readbacks` for. The page BAT's directory
    page links to."""
    agenda_at = config.get().agenda.public_url or ""
    return await quart.render_template("readbacks.html", svelte_page="readbacks", agenda_at=agenda_at)


@dataclasses.dataclass(frozen=True)
class DocSection:
    """One fragment of the documentation page.

    `roles` names the roles whose work the fragment describes, or is empty for the parts that
    are everybody's. The page renders every section - a reader has to be able to look up a role
    they do not hold yet - and `mine` only marks the ones they do."""

    key: str
    title: str
    roles: tuple[Role, ...] = ()
    mine: bool = False

    @property
    def anchor(self) -> str:
        return f"doc-{self.key}"


_DOC_SECTIONS: Final[tuple[DocSection, ...]] = (
    DocSection("overview", "What this tool is for"),
    DocSection("secretary", "Secretary", (Role.SECRETARY,)),
    DocSection("admin", "Admin", (Role.ADMIN,)),
)


def _render_markdown(key: str) -> str:
    """One fragment under app/md/documentation, its `##` shifted to an h3 under the page's h2."""
    with open(f"{_MARKDOWN_DIR}/documentation/{key}.md", encoding="utf-8") as fragment:
        return markdown.markdown(
            fragment.read(),
            extensions=["toc", "tables", "fenced_code"],
            extension_configs={"toc": {"baselevel": 2}},
        )


@CLIENT.route("/documentation")
@require_role(*DOCUMENTATION_ROLES, to="read the documentation")
async def documentation() -> str:
    user = await access.user_or_abort()
    sections = [
        dataclasses.replace(section, mine=user.has_any_role(section.roles)) if section.roles else section
        for section in _DOC_SECTIONS
    ]
    rendered = {section.key: _render_markdown(section.key) for section in sections}
    return await quart.render_template("documentation.html", sections=sections, rendered=rendered)


@CLIENT.route("/<path:_path>")
async def catch_all(_path: str) -> Any:
    """A catch-all so this blueprint answers an unknown path with its own 404 page."""
    quart.abort(404)
