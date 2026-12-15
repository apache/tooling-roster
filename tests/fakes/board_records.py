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

"""The board records feed, faked on loopback for whoever asks it over HTTP: the four routes its client asks
(`app.actions.board_record_client`), which are every call it has. Its state is what those routes answer from - the publication
log, the newest document of each meeting published, and every decision and appointment recorded - each as
the client's own model takes it. It answers as the routes do (`app.api.routes.board_records`): the log in
cursor order, from the entry after a cursor, 400 for a cursor it cannot read and 404 for one it does not
hold; a meeting's newest document, or 404; the decisions taken on or after a day, newest first by the day
taken and then by id; and the appointments of the meetings on or after a day, in the order recorded."""

from __future__ import annotations

import datetime
import json
import pathlib
import re
from typing import TYPE_CHECKING, Any, ClassVar, Final, Literal

import jsonschema
import pydantic
from aiohttp import web
from werkzeug.exceptions import BadRequest, NotFound, ServiceUnavailable

from app.actions import board_record_client as feed
from tests.fakes.serving import Fake, json_answer, plain_answer

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tests.fakes.serving import Answer

LOG: Final = "GET /api/board-records/publications"
DECISIONS: Final = "GET /api/board-records/decisions?since=0001-01-01"
APPOINTMENTS: Final = "GET /api/board-records/appointments?since=0001-01-01"

_DOCUMENT_SCHEMA: Final = jsonschema.Draft202012Validator(
    json.loads((pathlib.Path(__file__).resolve().parents[2] / "schema" / "board-records-2.1.json").read_text("utf-8"))
)

_VERBS: Final = feed.SEATING | {feed.RESIGNED}
"""The verbs an appointment is recorded with."""


class BoardRecordsFake(Fake):
    service: ClassVar[str] = "board_records"

    def __init__(self) -> None:
        super().__init__()
        self.log: list[dict[str, Any]] = []
        """Every publication, as `Publication.document` writes it, in no order that matters: the route answers
        cursor order."""
        self.documents: dict[str, dict[str, Any]] = {}
        """The newest document of each meeting published, by meeting."""
        self.decisions: list[dict[str, Any]] = []
        """Every decision, as `Decision` dumps it, in no order that matters: the route answers newest first."""
        self.appointments: list[dict[str, Any]] = []
        """Every appointment, as `Appointment` dumps it, in the order the route answers them: by meeting, and
        then as recorded, which an appointment does not say."""

    def routes(self) -> list[web.RouteDef]:
        return [
            web.get("/api/board-records/publications", self._log, name="publications"),
            web.get("/api/board-records/decisions", self._decisions, name="decisions"),
            web.get("/api/board-records/appointments", self._appointments, name="appointments"),
            # after the three above, which it would answer in their place
            web.get("/api/board-records/{meeting}", self._document, name="document"),
        ]

    async def _log(self, request: web.Request) -> web.Response:
        log = sorted(self.log, key=_cursor)
        after = request.query.get("after")
        if after is None:
            return json_answer(200, log)
        meeting, _, sequence = after.rpartition("/")
        if not meeting or not re.fullmatch(r"[0-9]{1,18}", sequence):
            return plain_answer(BadRequest("after is <meeting>/<sequence>"))
        cursor = (meeting, int(sequence))
        if cursor not in {_cursor(entry) for entry in log}:
            return plain_answer(NotFound("no such publication in the log"))
        return json_answer(200, [entry for entry in log if _cursor(entry) > cursor])

    async def _document(self, request: web.Request) -> web.Response:
        found = self.documents.get(request.match_info["meeting"])
        return plain_answer(NotFound()) if found is None else json_answer(200, found)

    async def _decisions(self, request: web.Request) -> web.Response:
        try:
            since = _day(request)
        except BadRequest as error:
            return plain_answer(error)
        taken = [decision for decision in self.decisions if _on(decision["decided_on"]) >= since]
        return json_answer(200, sorted(taken, key=lambda d: (d["decided_on"], d["id"]), reverse=True))

    async def _appointments(self, request: web.Request) -> web.Response:
        try:
            since = _day(request)
        except BadRequest as error:
            return plain_answer(error)
        return json_answer(200, [found for found in self.appointments if _on(found["agenda_id"]) >= since])

    def unavailable_answer(self, route: str) -> web.Response:
        # no route of the feed answers 503 of its own: what BAT's `/api` answers for one with no message
        return plain_answer(ServiceUnavailable())

    def loaded(self, answers: Mapping[str, Answer]) -> None:
        """From the answers of `BOARD_RECORDS_STATE` (`tests.fakes.cases`), and the document of each meeting
        the log lists. The log and the decisions are taken in the reverse of their order, so that the order
        the fake answers in is its own; the appointments are not, since an appointment does not say its place."""
        for entry in reversed(answers[LOG].body):
            self.log.append(feed.Publication.model_validate(entry).document())
        for meeting in {entry["meeting"] for entry in self.log}:
            self.documents[meeting] = _as_written(answers[f"GET /api/board-records/{meeting}"].body)
        for decision in reversed(answers[DECISIONS].body):
            self.decisions.append(_DECISION.dump_python(_DECISION.validate_python(decision), mode="json"))
        for appointment in answers[APPOINTMENTS].body:
            self.appointments.append(_appointment(appointment))

    def publish(self, document: Mapping[str, Any]) -> dict[str, Any]:
        """A publication of `document`'s meeting, under the next sequence it has, at the time the document
        says: logged, and kept as the meeting's newest document. `jsonschema.ValidationError` for a document
        that is not one of board-records-2.1, and `ValueError` for one the route does not write (`_as_written`)."""
        meeting = document["meeting"]
        sequence = 1 + max((entry["sequence"] for entry in self.log if entry["meeting"] == meeting), default=0)
        kept = _as_written({**document, "sequence": sequence})
        entry = feed.Publication.model_validate(
            {"meeting": meeting, "sequence": sequence, "published": kept["published"]}
        ).document()
        if entry["published"] != kept["published"]:
            raise ValueError(f"the log writes a publication's time as {entry['published']}, not {kept['published']}")
        self.log.append(entry)
        self.documents[meeting] = kept
        return kept

    def decide(
        self,
        *,
        agenda_id: str,
        title: str,
        origin: Literal["authored", "derived"] = "authored",
        decided_on: str | None = None,
        entity_id: str | None = None,
        outcome: str | None = None,
        changes: list[dict[str, Any]] | None = None,
        reports_to: str | None = None,
    ) -> dict[str, Any]:
        """A decision recorded after every other, under the next id: taken the day of its meeting unless
        `decided_on` says."""
        decision = feed.Decision(
            id=1 + max((found["id"] for found in self.decisions), default=0),
            origin=origin,
            agenda_id=agenda_id,
            decided_on=_on(decided_on or agenda_id),
            entity_id=entity_id,
            title=title,
            outcome=outcome,
            changes=changes,
            reports_to=reports_to,
        )
        dumped = decision.model_dump(mode="json")
        self.decisions.append(dumped)
        return dumped

    def appoint(self, *, agenda_id: str, office_id: str, person_uid: str | None, verb: str) -> dict[str, Any]:
        """An appointment recorded after every other: after the last of a meeting on or before its own, where
        the route answers a row stored later, and before those of any later meeting."""
        found = _appointment({"agenda_id": agenda_id, "office_id": office_id, "person_uid": person_uid, "verb": verb})
        at = sum(1 for kept in self.appointments if _on(kept["agenda_id"]) <= _on(agenda_id))
        self.appointments.insert(at, found)
        return found


_DECISION: Final = pydantic.TypeAdapter(feed.Decision)
_APPOINTMENT: Final = pydantic.TypeAdapter(feed.Appointment)


def _appointment(appointment: Mapping[str, Any]) -> dict[str, Any]:
    """`appointment`, as the client's model reads it and the route writes it, with a verb the feed has."""
    dumped = _APPOINTMENT.dump_python(_APPOINTMENT.validate_python(appointment, strict=True), mode="json")
    if dumped["verb"] not in _VERBS:
        raise ValueError(f"an appointment is {sorted(_VERBS)}, not {dumped['verb']}")
    return dumped


def _cursor(entry: Mapping[str, Any]) -> tuple[str, int]:
    return entry["meeting"], entry["sequence"]


def _on(day: str) -> datetime.date:
    return datetime.date.fromisoformat(day)


def _day(request: web.Request) -> datetime.date:
    """`?since=` as a day, written `YYYY-MM-DD` and nothing else `date.fromisoformat` reads; `BadRequest` for
    anything else, as the route says it."""
    day = request.query.get("since")
    try:
        on = datetime.date.fromisoformat(day or "")
    except ValueError:
        on = None
    if on is None or on.isoformat() != day:
        raise BadRequest("since is a day, YYYY-MM-DD")
    return on


def _as_written(document: dict[str, Any]) -> dict[str, Any]:
    """`document`, where it is one of board-records-2.1 that the route writes (`board_record_feed.document_for`):
    with its appointments, without reports, and `authored` where it has decisions - which are the authored
    ones - and `derived` where it has none. `ValueError` for another."""
    _DOCUMENT_SCHEMA.validate(document)
    if "appointments" not in document:
        raise ValueError("the route writes a meeting's appointments, if none: []")
    if "reports" in document:
        raise ValueError("the route writes no reports")
    origin = "authored" if document["decisions"] else "derived"
    if document["origin"] != origin:
        raise ValueError(f"the route writes a document with {len(document['decisions'])} decisions as {origin}")
    return document
