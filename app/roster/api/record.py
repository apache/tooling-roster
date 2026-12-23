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

"""The roster service's second input: what nobody's board decision says.

The board establishes a PMC once, and the PMC adds and removes people for twenty years without the
board hearing of it. Those changes - PMC members, committers, a body's site and description, a
correction - are made here, dated, and logged with who made them. Reading is open to anyone signed
in; writing to the Secretary, an admin, and the body's own chair.

Every membership change is dated: a departure recorded here is the only departure anywhere that
has a day, since two snapshots of a roster establish only that somebody left between them.

Until the flip (`roster.of_record`), committee-info.txt is of record for what it carries - a PMC's
members, a body's details - and those writes answer 409: the roster is read from the file again
every day, and a change made only here would be gone the next. Committers, which the file has never
carried, are the record's from the start.
"""

from __future__ import annotations

import contextlib
import dataclasses
import datetime
import functools
import json
import logging
import re
import urllib.parse
from typing import TYPE_CHECKING, Any, Final

import pydantic
import quart
import quart_schema
import yaml
from asfauthz.quart import access
from asfauthz.quart.api import API, callable_by
from asfauthz.roles import Role
from asfauthz.service_identity import AGENDA, DIRECTORY

from app import config, read_only
from app.roster import bodies as roster_bodies
from app.roster import changes, files, invitations, names, podlings, service, store
from app.roster.committee_info import ReadingError
from app.roster.feed import seed_if_needed
from app.roster.record import VACANT, Body, Kind, Membership, index_of, list_domain, private_list
from app.roster.store import Change

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

    from asfauthz.quart.access import Reader

    from app.roster.tables import RosterEvent

    May = Callable[[Reader, Body, store.Roster], bool]
    """Whether this user may make this write to this body, in this roster."""

_LOGGER: Final[logging.Logger] = logging.getLogger(__name__)

_EDITORS: tuple[Role, ...] = (Role.SECRETARY, Role.ADMIN)


_PRESIDENT: Final[str] = "president"
"""The President's office, by its id in the record."""


def _chairs(body: Body) -> str:
    return f"only the Secretary, an admin or the chair of {body.name}, where it is a PMC, may change its roster"


def _members(body: Body) -> str:
    return f"only the Secretary, an admin or the PMC of {body.name} may add a committer to it"


def _runners(body: Body) -> str:
    return f"only the Secretary, an admin or whoever runs {body.name} may add to its {_circle(body)}"


@dataclasses.dataclass
class Joining:
    uid: str
    joined: str | None = None
    """`YYYY-MM-DD`; today where it is left out."""
    vote: str | None = None
    """For a committer: a link to the PMC's vote, quoted in the notice to its private list. Optional."""


@dataclasses.dataclass
class Details:
    site: str | None = None
    description: str | None = None
    comment: str | None = None


def _today() -> str:
    return datetime.datetime.now(datetime.UTC).date().isoformat()


def _body_or_abort(roster: store.Roster, body_id: str) -> Body:
    body = roster.bodies.get(body_id)
    if body is None:
        quart.abort(404, description=f"the roster has no body '{body_id}'")
    return body


def _of_record_or_abort(what: str) -> None:
    """While committee-info.txt is of record, what it carries is changed there and nowhere else: the
    roster is read from it again every day, and a change made only here would be gone the next."""
    if not config.get().roster.of_record:
        quart.abort(409, description=f"committee-info.txt is of record for {what}: change it there")


def _current_or_abort(body: Body) -> None:
    if not body.current:
        quart.abort(409, description=f"{body.name} has ended: there is nothing in it to resign or appoint")


def _appointable_or_abort(uid: str) -> None:
    """Somebody the web layer's roles know. Not the vacancy: leaving a chair vacant is a resignation."""
    if uid == VACANT or not access.roles().knows(uid):
        quart.abort(400, description=f"'{uid}' is nobody BAT knows, so nobody to appoint")


def _held(uid: str | None) -> str | None:
    """Who holds a chair or an office, as the read API says it: nobody, rather than the vacancy's uid."""
    return None if uid == VACANT else uid


def _day_or_abort(day: str | None) -> str:
    if day is None:
        return _today()
    try:
        on = datetime.date.fromisoformat(day)
    except ValueError:
        quart.abort(400, description=f"'{day}' is not a day")
    if on.isoformat() != day or day > _today():
        quart.abort(400, description=f"'{day}' is not a day that has happened yet")
    return day


def _secretary(user: Reader, _body: Body, _roster: store.Roster) -> bool:
    return any(user.can_assume_role(role) for role in _EDITORS)


def _chair(user: Reader, body: Body, roster: store.Roster) -> bool:
    """The Secretary, an admin, or a PMC's own chair. A board committee changes by resolution and a
    President's committee by the President, as committee-info.txt says of both, and not by its chair."""
    return _secretary(user, body, roster) or (body.kind == Kind.PMC and body.chair == user.uid)


def _member(user: Reader, body: Body, roster: store.Roster) -> bool:
    """The Secretary, an admin, a PMC's chair, or anybody on its PMC: any of them may add a committer the
    PMC voted in, and the notice to its private list says who did. The chair is asked of as chair, since
    the board appoints one without the record yet listing them on the PMC."""
    return _chair(user, body, roster) or (body.kind == Kind.PMC and user.uid in body.members())


def _runs(user: Reader, body: Body, roster: store.Roster) -> bool:
    """The Secretary, an admin, a PMC's own chair, or an office's own holder - who keeps its advisory
    committee."""
    return _chair(user, body, roster) or (body.kind.is_office and body.holder == user.uid)


def _themselves(uid: str) -> May:
    """The Secretary, an admin, or the person the write is about."""
    return lambda user, body, roster: _secretary(user, body, roster) or user.uid == uid


def _president(user: Reader, body: Body, roster: store.Roster) -> bool:
    """The Secretary, an admin, or the President - as the record has it, and not as BAT's roster last
    loaded it: a President who has just resigned is not the President any more."""
    office = roster.bodies.get(_PRESIDENT)
    return _secretary(user, body, roster) or (office is not None and office.current and office.holder == user.uid)


async def _writer(roster: store.Roster, body: Body, may: May, refusal: Callable[[Body], str]) -> str:
    """The uid of whoever is asking, where they may make this write to this body - or a 403."""
    user = await access.reader_or_abort()
    if may(user, body, roster):
        return user.uid
    quart.abort(403, description=refusal(body))


async def _save(
    roster: store.Roster,
    body: Body,
    summary: str | Sequence[str] | None,
    made: store.Provenance,
    *,
    unread: str | None = None,
) -> quart.Response:
    """Save what changed - one change, or several made as one - and once the roster is of record, commit
    the files first.

    A commit that fails saves nothing and answers 503: committee-info is where an edit made round the
    roster is read back from, so a change saved without it would be taken back by the next write.
    Repeating the write is the way to make it. A save that fails after the commit landed is a 500
    that says so: the file has the change, and the record reads it back at the next write, without
    the day or who made it. `unread` is what the files do not carry, and so no read-back gives back -
    a committer's change - which the 500 says was not made.
    """
    said = [summary] if isinstance(summary, str) else list(summary or [])
    if not said:
        return _as_written(body.document())
    try:
        await files.save(roster, [Change(body.id, each) for each in said], made)
    except files.OutOfDateError, read_only.ReadOnlyError:
        raise  # made again from the start (`_again_if_out_of_date`), or refused before any commit: 503 (`app.api`)
    except files.UncarriedError as ex:
        _LOGGER.warning("roster: %s, so %s was not changed", ex, body.id)
        quart.abort(409, description=f"{ex}. Nothing was changed: the file has to be put right in svn first")
    except files.NotCommittedError:
        _LOGGER.exception("roster: committee-info was not committed, so %s was not changed", body.id)
        quart.abort(503, description="committee-info.txt could not be committed, so nothing was changed: try again")
    except Exception:
        _LOGGER.exception("roster: committee-info was committed for %s and the record was not saved", body.id)
        quart.abort(
            500,
            description="committee-info.txt was committed, and the roster could not record it: it is read back "
            "from the file at the next write, without the day or who made the change"
            + (f". {unread}" if unread else ""),
        )
    return _as_written(body.document())


def _as_written(document: Any) -> quart.Response:
    """A roster document with its keys as the roster's schemas write them. The app camel-cases every key it
    serialises (`convert_casing`), and `office_since` served as `officeSince` is a key no schema has: these
    are a contract with readers that are not BAT's own pages."""
    return quart.Response(json.dumps(document), 200, content_type="application/json")


async def _seeded() -> None:
    """Reads take no lock and load nothing they do not return; only the first one ever seeds."""
    if not await store.is_seeded():
        async with store.LOCK:
            await seed_if_needed()


@API.route("/roster/record", methods=["GET"])
@callable_by(AGENDA, DIRECTORY)
async def roster_index() -> quart.Response:
    """An index of every body; with `?documents=true`, that value alone, every body's document (`_documents`)."""
    if quart.request.args.get("documents") == "true":
        return await _documents()
    await _seeded()
    bodies = [Body.model_validate(row.document) for row in await service.get_roster_bodies()]
    return _as_written([entry.model_dump(mode="json") for entry in index_of(bodies)])


async def _documents() -> quart.Response:
    """Every body of the record as stored, current and ended, as its document, in the store's order (by id):
    what `app.roster.client.record` answers, which seeds nothing - a record never seeded answers no bodies. To
    whoever may read the index, and each document at `/api/roster/record/<id>`: anyone signed in."""
    return _as_written([body.document() for body in (await store.load()).bodies.values()])


@API.route("/roster/record/<body_id>", methods=["GET"])
async def roster_body(body_id: str) -> quart.Response:
    await _seeded()
    row = await service.get_roster_body(body_id)
    if row is None:
        quart.abort(404, description=f"the roster has no body '{body_id}'")
    return _as_written(row.document)


_MEMBERSHIP_CHANGES: dict[tuple[bool, bool], Any] = {
    (False, True): changes.add_pmc_member,
    (False, False): changes.remove_pmc_member,
    (True, True): changes.add_committer,
    (True, False): changes.remove_committer,
}
"""By (committers, joining)."""


def _again_if_out_of_date[**P, T](write: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    """A write svn refused as out of date, made once more from the start (`files.again_if_out_of_date`); a
    second refusal is a 409."""

    @functools.wraps(write)
    async def again(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return await files.again_if_out_of_date(lambda: write(*args, **kwargs))
        except files.OutOfDateError as ex:
            _LOGGER.warning("roster: committee-info was committed to under a write twice, so it was not made: %s", ex)
            quart.abort(
                409,
                description="committee-info.txt was committed to in svn under this change twice, so nothing "
                "was changed: try again",
            )

    return again


@contextlib.asynccontextmanager
async def _roster_for_update(
    body_id: str, may: May = _chair, refusal: Callable[[Body], str] = _chairs
) -> AsyncIterator[tuple[store.Roster, Body, str]]:
    """The roster at the files' head, held for a write to one body, with the body and who is writing.

    Whether they may is asked of the stored record first, so a request nobody may make costs no svn
    update and holds up no other writer; and again of the record at head, which may have been changed
    round the roster since. Files the reader refuses are a 409, which the file's editor has to fix.
    """
    await _seeded()
    stored = await store.load()
    await _writer(stored, _body_or_abort(stored, body_id), may, refusal)
    async with store.LOCK:
        try:
            async with files.for_update() as roster:
                body = _body_or_abort(roster, body_id)
                yield roster, body, await _writer(roster, body, may, refusal)
        except ReadingError as ex:
            quart.abort(409, description=f"committee-info cannot be read, so nothing was changed: {ex}")


_COMMITTEES: Final = (Kind.BOARD_COMMITTEE, Kind.PRESIDENTS_COMMITTEE)


def _circle(body: Body) -> str:
    """What a body calls the list the record keeps as `pmc`: an office's is its advisory committee, and a
    board or President's committee's is the committee itself."""
    if body.kind.is_office:
        return "advisory committee"
    return "committee" if body.kind in _COMMITTEES else "PMC"


def _headed_or_abort(body: Body) -> None:
    """committee-info.txt heads a committee's members with the month it was established, and the parser
    reads no heading without one: a member added under none would be read back as the committee's above
    it, or lost. A committee with no block yet and no such month is refused its first member."""
    if body.kind in _COMMITTEES and body.established is None and not body.members():
        quart.abort(
            409,
            description=f"committee-info.txt lists the members of {body.name} under the month it was "
            "established, and has none for it: nothing was changed",
        )


def _who_may_change(uid: str, *, committers: bool, join: bool) -> tuple[May, Callable[[Body], str]]:
    """Anybody on a PMC adds a committer, and its chair takes one off - or the committer goes themselves.
    Its chair adds PMC members, as an office's holder adds to its advisory committee. Off the PMC, a member
    is taken by the Secretary or an admin, or by an office's holder, or goes themselves: not by a PMC's
    chair."""
    if committers:
        if join:
            return _member, _members

        def leaves(user: Reader, body: Body, roster: store.Roster) -> bool:
            # an ended body's committers are kept as they were when it ended
            return _chair(user, body, roster) or (user.uid == uid and body.current)

        def kept(body: Body) -> str:
            if not body.current:
                return f"{body.name} has ended: only the Secretary, an admin or its chair changes its committers"
            return f"only the Secretary, an admin, the chair of {body.name} or {uid} may take {uid} off its committers"

        return leaves, kept
    if join:
        return _runs, _runners

    def may(user: Reader, body: Body, roster: store.Roster) -> bool:
        return _themselves(uid)(user, body, roster) or (body.kind.is_office and body.holder == user.uid)

    def refusal(body: Body) -> str:
        holder = ", its officer" if body.kind.is_office else ""
        return f"only the Secretary, an admin{holder} or {uid} may take {uid} off the {_circle(body)} of {body.name}"

    return may, refusal


@dataclasses.dataclass(frozen=True)
class _Asked:
    """One membership change as its request asks it: who, from or to what day, and on what vote."""

    uid: str
    on: str | None
    vote: str | None = None
    pmc_too: bool = False
    """For a committer leaving: off the PMC as well, in the same write."""


def _and_the_pmc(uid: str, may: May) -> tuple[May, Callable[[Body], str]]:
    """Off the committers and the PMC at once: whoever may make both changes."""
    off_the_pmc, _ = _who_may_change(uid, committers=False, join=False)

    def both(user: Reader, body: Body, roster: store.Roster) -> bool:
        return may(user, body, roster) and off_the_pmc(user, body, roster)

    def refusal(body: Body) -> str:
        return f"only the Secretary, an admin or {uid} may take {uid} off both the committers and PMC of {body.name}"

    return both, refusal


def _changed_or_abort(body: Body, uid: str, day: str, *, committers: bool, join: bool) -> str | None:
    """Make one membership change, and say it as the history logs it - or None where it changed nothing."""
    if join and not committers:
        _headed_or_abort(body)
    try:
        changed = _MEMBERSHIP_CHANGES[committers, join](body, uid, day)
    except pydantic.ValidationError as ex:
        quart.abort(400, description=f"not a uid: {ex.errors()[0]['msg']}")
    except changes.RefusedChangeError as ex:
        quart.abort(400, description=str(ex))
    if not committers and not join and uid == body.chair:
        quart.abort(
            409, description=f"{uid} chairs {body.name}: the chair is resigned first, then the {_circle(body)} left"
        )
    circle = _circle(body)
    role = "a committer" if committers else f"{'an' if circle[0] in 'aeiou' else 'a'} {circle} member"
    return f"{uid} {'joined' if join else 'left'} as {role} on {day}" if changed else None


@_again_if_out_of_date
async def _change_membership(body_id: str, asked: _Asked, *, committers: bool, join: bool) -> Any:
    uid = asked.uid
    if not committers or asked.pmc_too:
        # committers are the record's own; a PMC's roster is committee-info.txt's until the flip
        _of_record_or_abort("a PMC's members")
    may, refusal = _who_may_change(uid, committers=committers, join=join)
    if asked.pmc_too:
        may, refusal = _and_the_pmc(uid, may)
    async with _roster_for_update(body_id, may, refusal) as (roster, body, by):
        day = _day_or_abort(asked.on)
        said = [_changed_or_abort(body, uid, day, committers=committers, join=join)]
        if asked.pmc_too:
            # nothing is saved before both are made, so a refusal of either leaves both as they were
            said.append(_changed_or_abort(body, uid, day, committers=False, join=False))
        unread = _committers_unread(uid, join=join) if committers and said[0] is not None else None
        made = store.Provenance("api", by=by, vote=asked.vote)
        return await _save(roster, body, [each for each in said if each is not None], made, unread=unread)


def _committers_unread(uid: str, *, join: bool) -> str:
    """What a save that fails after the commit leaves undone of a committer's change: all of it."""
    carried = "committee-info.txt does not carry committers, so"
    if join:
        return f"{carried} {uid} is not one of them yet. Ask again to add {uid}"
    return f"{carried} {uid} is still one of them. Ask again to take {uid} off the committers"


@API.route("/roster/record/<body_id>/pmc", methods=["POST"])
@quart_schema.validate_request(Joining)
async def add_pmc_member(body_id: str, data: Joining) -> Any:
    return await _change_membership(body_id, _Asked(data.uid, data.joined), committers=False, join=True)


@API.route("/roster/record/<body_id>/pmc/<uid>", methods=["DELETE"])
async def remove_pmc_member(body_id: str, uid: str) -> Any:
    left = _Asked(uid, quart.request.args.get("left"))
    return await _change_membership(body_id, left, committers=False, join=False)


@API.route("/roster/record/<body_id>/committers", methods=["POST"])
@quart_schema.validate_request(Joining)
async def add_committer(body_id: str, data: Joining) -> Any:
    joining = _Asked(data.uid, data.joined, _vote_or_abort(data.vote))
    return await _change_membership(body_id, joining, committers=True, join=True)


@API.route("/roster/record/<body_id>/committers/<uid>", methods=["DELETE"])
async def remove_committer(body_id: str, uid: str) -> Any:
    """`?also=pmc` takes them off the PMC too, in the same write: a PMC member leaving both."""
    also = quart.request.args.getlist("also")
    if also not in ([], ["pmc"]):
        quart.abort(400, description="the one thing left with the committers is the PMC: also=pmc, given once")
    left = _Asked(uid, quart.request.args.get("left"), pmc_too=also == ["pmc"])
    return await _change_membership(body_id, left, committers=True, join=False)


def _change_fields(body: Body, data: Details) -> list[str]:
    said: list[str] = []
    for field in ("site", "description", "comment"):
        value = getattr(data, field)
        if value is not None and value != getattr(body, field):
            setattr(body, field, value)
            said.append(field)
    return said


_RE_SITE: Final[re.Pattern[str]] = re.compile(r"^https?://[^\s/]+\.[^\s/]+(/\S*)?$")
_RE_VOTE: Final[re.Pattern[str]] = re.compile(r"^https://[^\s/]+\.[^\s/]+(/\S*)?$")
_LONGEST_VOTE: Final[int] = 500


def _details_or_abort(data: Details) -> Details:
    """The details as written, trimmed - or a 400. A blank value says nothing, and is no way to take one
    away: it would be written into committee-info.yaml as an empty value. And a site is where a PMC's
    mailing lists are read from (`app.roster.record.list_domain`), so one that is not a web address
    would take them away."""
    trimmed = {field: value.strip() if value is not None else None for field, value in dataclasses.asdict(data).items()}
    if blank := [field for field, value in trimmed.items() if value == ""]:
        quart.abort(400, description=f"{', '.join(blank)} is empty: leave it out to keep what the body has")
    if trimmed["site"] is not None and not _RE_SITE.match(trimmed["site"]):
        quart.abort(400, description=f"'{trimmed['site']}' is not a web address: write it as https://...")
    return Details(**trimmed)


def _vote_or_abort(vote: str | None) -> str | None:
    """A link to the vote, trimmed, or None where none was given; anything that is not a web page is refused
    rather than quoted to a private list."""
    link = (vote or "").strip()
    if not link:
        return None
    if len(link) > _LONGEST_VOTE or not _RE_VOTE.match(link):
        quart.abort(
            400, description="the vote link is not a web address: give it as https://lists.apache.org/thread/..."
        )
    return link


@API.route("/roster/record/<body_id>", methods=["PATCH"])
@quart_schema.validate_request(Details)
@_again_if_out_of_date
async def change_details(body_id: str, data: Details) -> Any:
    _of_record_or_abort("a body's details")
    details = _details_or_abort(data)
    async with _roster_for_update(body_id) as (roster, body, by):
        if body.kind.is_office:
            # committee-info.yaml has no entry for an office, so a detail kept here would be rendered
            # nowhere and gone at the next read-back
            quart.abort(409, description=f"committee-info does not keep {body.name}'s description or website")
        _site_or_abort(body, details.site, await access.reader_or_abort(), roster)
        said = _change_fields(body, details)
        summary = f"changed {', '.join(said)}" if said else None
        return await _save(roster, body, summary, store.Provenance("api", by=by))


def _site_or_abort(body: Body, site: str | None, user: Reader, roster: store.Roster) -> None:
    """A PMC's mailing lists are named after the apache.org subdomain its site is on (`list_domain`, never
    www), and the board's mail about the PMC goes there. So a PMC's site is on one, and moving it to another
    moves the lists: that is the Secretary's or an admin's, not the chair's. A PMC with no site yet has no
    lists named; its own id is where the chair may put them."""
    if site is None or body.kind != Kind.PMC:
        return
    host = urllib.parse.urlsplit(site).hostname or ""
    prefix = list_domain(body.kind, site) if host.endswith(".apache.org") else None
    if prefix is None:
        quart.abort(400, description=f"'{site}' is not on apache.org, where {body.name}'s mailing lists are")
    if prefix != (list_domain(body.kind, body.site) or body.id) and not _secretary(user, body, roster):
        quart.abort(
            403,
            description=(
                f"{site} would move {body.name}'s mailing lists to {prefix}.apache.org: the Secretary does that"
            ),
        )


@dataclasses.dataclass
class Resigning:
    uid: str | None = None
    """Who resigns: whoever is asking, where it is left out. Anybody else is recorded by the Secretary
    or an admin, from the letter."""
    left: str | None = None
    """`YYYY-MM-DD`; today where it is left out."""


@API.route("/roster/record/<body_id>/resign", methods=["POST"])
@quart_schema.validate_request(Resigning)
@_again_if_out_of_date
async def resign(body_id: str, data: Resigning) -> Any:
    """Give up what one holds on a body: an office or a chair, left vacant, or a seat on the board.

    Anybody may resign, and only themselves: an officer, a committee's chair, a director."""
    _of_record_or_abort("who holds an office or a chair, and who sits on the board")
    if data.uid is not None and not data.uid:
        quart.abort(400, description="say who resigns, or leave uid out for yourself")
    uid = data.uid if data.uid is not None else (await access.reader_or_abort()).uid

    def refusal(body: Body) -> str:
        return f"only the Secretary, an admin or {uid} may resign for {uid} from {body.name}"

    async with _roster_for_update(body_id, _themselves(uid), refusal) as (roster, body, by):
        _current_or_abort(body)
        day = _day_or_abort(data.left)
        try:
            summary = changes.resign(body, uid, day)
        except changes.RefusedChangeError as ex:
            quart.abort(400, description=str(ex))
        if summary is None:
            quart.abort(409, description=f"{uid} holds nothing on {body.name} to resign from")
        return await _save(roster, body, summary, store.Provenance("api", by=by))


@dataclasses.dataclass
class Appointing:
    uid: str


@API.route("/roster/record/<body_id>/chair", methods=["PUT"])
@quart_schema.validate_request(Appointing)
@_again_if_out_of_date
async def appoint_chair(body_id: str, data: Appointing) -> Any:
    """The chair of one of the President's committees, which the President appoints. Every other
    chair is the board's to appoint, by resolution, and reaches the roster through its feed."""
    _of_record_or_abort("who chairs a committee")

    def refusal(body: Body) -> str:
        return f"only the President, the Secretary or an admin may appoint the chair of {body.name}"

    async with _roster_for_update(body_id, _president, refusal) as (roster, body, by):
        try:
            _current_or_abort(body)
            _appointable_or_abort(data.uid)
            changed = changes.appoint_chair(body, data.uid)
        except pydantic.ValidationError as ex:
            quart.abort(400, description=f"not a uid: {ex.errors()[0]['msg']}")
        except changes.RefusedChangeError as ex:
            quart.abort(409, description=str(ex))
        summary = f"{data.uid} appointed chair of {body.name} by the President" if changed else None
        return await _save(roster, body, summary, store.Provenance("api", by=by))


def _current(memberships: list[Membership] | None) -> list[str] | None:
    return None if memberships is None else [m.uid for m in memberships if m.current]


@API.route("/roster/record/<body_id>/people", methods=["GET"])
async def roster_people(body_id: str) -> quart.Response:
    """Who is in one body now: its chair or holder, its PMC - the board's directors, for the board - and
    its committers, or null where the roster does not track them yet."""
    await _seeded()
    row = await service.get_roster_body(body_id)
    if row is None:
        quart.abort(404, description=f"the roster has no body '{body_id}'")
    body = Body.model_validate(row.document)
    people = {
        "id": body.id,
        "name": body.name,
        "kind": str(body.kind),
        "current": body.current,
        "chair": _held(body.chair),
        "holder": _held(body.holder),
        "pmc": _current(body.pmc),
        "committers": _current(body.committers),
    }
    return _as_written(people)


async def _history(body: Body) -> list[RosterEvent]:
    """Every event of this body, under each id it has had (`service.get_body_events`), newest first."""
    ids = [*(former.id for former in body.former), body.id]
    return list(reversed(await service.get_body_events(ids)))


@API.route("/roster/record/<body_id>/events", methods=["GET"])
async def roster_events(body_id: str) -> quart.Response:
    """What changed on one body, newest first, and on what authority: `source` is `feed` for a board
    decision, with the meeting it was published for; `api` for a change made through this API, with who
    made it; `seed` for what was read from committee-info - the first reading, or an edit made round the
    roster and read back; `import` for an import. Under every id the body has had, so a renamed body
    keeps the history it had before."""
    await _seeded()
    row = await service.get_roster_body(body_id)
    if row is None:
        quart.abort(404, description=f"the roster has no body '{body_id}'")
    body = Body.model_validate(row.document)
    events = await _history(body)
    return _as_written(
        [
            {
                "at": event.at.isoformat(),
                "source": event.source,
                "by": event.by,
                # `<meeting>/<sequence>`, and the meeting is what a reader goes to
                "meeting": event.publication.split("/")[0] if event.publication else None,
                "summary": event.summary,
                "vote": event.vote,
            }
            for event in events
        ]
    )


@API.route("/roster/record/<body_id>/may", methods=["GET"])
async def roster_may(body_id: str) -> quart.Response:
    """What the signed-in reader may change on one body, asked as each write asks it, for a page to offer
    only the changes a write would take. The write still decides: this answers from the stored record,
    and the write from the files at head.

    `committers.add` is for anybody on the PMC. `committers.remove` is `any` for the Secretary, an admin
    or the PMC's chair, `self` for a committer, who may go at any time, and null for nobody. `pmc.remove`
    is `any` for the Secretary, an admin, or an office's holder - anybody but the chair, who resigns the
    chair first, as the write says - `self` for a member who may only go themselves, and null for
    nobody. Before the flip nothing the files carry may be changed here, and `of_record` says why.
    `record_resignation` is the chair or holder whose resignation the reader may record from their
    letter, or null. `private_list` is where the notices go and the votes the forms link to are held, or null."""
    await _seeded()
    roster = await store.load()
    body = _body_or_abort(roster, body_id)
    user = await access.reader_or_abort()
    of_record = config.get().roster.of_record
    chair = _chair(user, body, roster)
    remove: str | None = None
    if of_record and (_secretary(user, body, roster) or (body.kind.is_office and body.holder == user.uid)):
        remove = "any"
    elif of_record and user.uid in body.members() and user.uid != body.chair:
        remove = "self"
    return _as_written(
        {
            "uid": user.uid,
            "of_record": of_record,
            "committers": {"add": _member(user, body, roster), "remove": _committers_removable(user, body, chair)},
            # its own question, not `committers.add`: an admin adds a committer and sees no invitation
            "invite": invitations.may_invite(user, body),
            "pmc": {"add": of_record and _runs(user, body, roster), "remove": remove},
            # an office has no entry in committee-info.yaml to keep a description or a website in
            "details": of_record and chair and not body.kind.is_office,
            # what `changes.resign` would find, asked of a copy
            "resign": of_record
            and body.current
            and changes.resign(body.model_copy(deep=True), user.uid, _today()) is not None,
            "appoint_chair": of_record
            and body.current
            and body.kind == Kind.PRESIDENTS_COMMITTEE
            and _president(user, body, roster),
            "record_resignation": _resignation_to_record(user, body, roster) if of_record else None,
            "private_list": private_list(body.id, body.kind, body.site, body.mail),
        }
    )


def _committers_removable(user: Reader, body: Body, chair: bool) -> str | None:
    """Whose committership the reader may end: anybody's, their own as a committer of a body that has not
    ended, or nobody's."""
    if chair:
        return "any"
    return "self" if body.current and user.uid in (_current(body.committers) or []) else None


def _resignation_to_record(user: Reader, body: Body, roster: store.Roster) -> str | None:
    """Whose resignation the Secretary or an admin may record from their letter: whoever holds the
    chair or the office, where that is somebody else. A director's is not offered: the board has no page."""
    held = body.holder if body.kind.is_office else body.chair
    if not body.current or held in (None, VACANT, user.uid) or not _secretary(user, body, roster):
        return None
    return held


_OFFICERS: Final[frozenset[Kind]] = frozenset(
    {Kind.EXECUTIVE_OFFICE, Kind.ADDITIONAL_OFFICE, Kind.BOARD_COMMITTEE, Kind.PRESIDENTS_COMMITTEE}
)


@API.route("/roster/officers", methods=["GET"])
async def roster_officers() -> quart.Response:
    """Every officer who is not a PMC's chair: the executive and additional offices' holders, and the
    chairs of the board's and the President's committees. A PMC's chair is on its own `people`."""
    await _seeded()
    bodies = [Body.model_validate(row.document) for row in await service.get_roster_bodies()]
    officers = [
        {"id": body.id, "name": body.name, "kind": str(body.kind), "uid": _held(body.holder or body.chair)}
        for body in bodies
        if body.current and body.kind in _OFFICERS
    ]
    return _as_written(officers)


@API.route("/roster/podlings", methods=["GET"])
@callable_by(AGENDA, DIRECTORY)
async def roster_podlings() -> quart.Response:
    """Every podling in the Incubator's register, as the roster reads podlings.xml for the rest of BAT
    (`app.roster.podlings`). Without a working copy, the published copy; with `?fetch=false`, 503."""
    try:
        found = await podlings.served(fetch=quart.request.args.get("fetch") != "false")
    except podlings.UnreadableError as error:
        quart.abort(503, description=f"the Incubator's register cannot be read: {error}")
    return _as_written(podlings.documents(found))


@API.route("/roster/names", methods=["GET"])
async def roster_names() -> quart.Response:
    """Every body and podling that renamed, with the name it goes by now and the names before it, as
    the roster reads committee-info and podlings.xml for the rest of BAT (`app.roster.names`). Read only:
    it changes no name lookup. 503 where either cannot be read, as `GET /api/roster/podlings` is."""
    register = await podlings.register(update=False)
    if register is None:
        quart.abort(503, description="the Incubator's register cannot be read")
    try:
        renamed = await roster_bodies.renamed()
    except (OSError, yaml.YAMLError, pydantic.ValidationError, ReadingError) as error:
        _LOGGER.error("roster: cannot read what was renamed from committee-info: %s", error)
        quart.abort(503, description="committee-info cannot be read")
    return _as_written(
        {
            "bodies": [body.document() for body in renamed],
            "podlings": [podling.document() for podling in names.of_register(register)],
        }
    )


@API.route("/roster/bodies", methods=["GET"])
@callable_by(AGENDA, DIRECTORY)
async def roster_current_bodies() -> quart.Response:
    """Every body section 1 lists today, with its people by uid, in section 1's order: what BAT loads its
    committees and offices from (`bodies.current`). Beside them, while the files carry them: the name
    and address each uid is written with, the yaml's titles, section 2, and what each body was called
    before. 503 where committee-info cannot be read into a record; `?recorded=true` answers the record as
    it was last read instead, which may be older than the files."""
    try:
        current = await roster_bodies.current(recorded=quart.request.args.get("recorded") == "true")
    except roster_bodies.READING_ERRORS as error:
        _LOGGER.error("roster: cannot read the bodies from committee-info: %s", error)
        quart.abort(503, description="committee-info cannot be read")
    return _as_written(current.document())
