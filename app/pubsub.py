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

import asyncio
import collections
import datetime
import logging
import os
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, Final, NamedTuple

import asfpy.pubsub
import pydantic

if TYPE_CHECKING:
    from app.config import PubSubConfig

_LOGGER = logging.getLogger(__name__)

# How long to wait before calling `asfpy.pubsub.listen` again after something escaped it.
# Reconnecting is its job; this is for an exception that is nobody's plan, so that one repeating
# is a log line every half minute rather than a hot loop. asfpy's own backoff resets on every
# payload, keepalives included, so a server that sends one line and hangs up is reconnected to
# with no delay at all - and invisibly, since no silence and no exception reaches this module.
_RESTART_DELAY: Final[float] = 30.0

# pypubsub sends a keepalive every 5 seconds, and asfpy gives up on a socket that has been
# silent for 11 (`ClientTimeout(sock_read=11)`) and reconnects without telling us - resetting
# its own retry delay to zero first, so the gap it leaves is about eleven seconds and not more.
# This has to sit between those two numbers to see it: comfortably above the cadence, and below
# the timeout, rather than above both where a reconnect passes underneath it.
_STREAM_SILENCE_SECONDS: Final[float] = 8.0

# BAT's catch-up is a working copy update per data source and a roster reload, so however often the
# stream breaks, a listener catches up at most this often.
_MIN_SECONDS_BETWEEN_CATCH_UPS: Final[float] = 60.0


def _now() -> datetime.datetime:
    """For the admin page, which wants a time a reader recognises."""
    return datetime.datetime.now(datetime.UTC)


def _elapsed() -> float:
    """For every duration measured here, because a wall clock stepped back by NTP would park a
    failed catch-up for the length of the step and blind the silence detector for the same
    period - both differences going negative. Same reasoning as #851."""
    return time.monotonic()


# How far back the counts on /admin/server-status look. Counted from process start instead, the
# same number reads differently on a process up for a day and one up for a month.
_HEALTH_WINDOW_SECONDS: Final[float] = 24 * 60 * 60


def _duration(seconds: float) -> str:
    """A span in its largest whole unit: "47 seconds", "1 hour"."""
    units = (("day", 86400), ("hour", 3600), ("minute", 60), ("second", 1))
    unit, size = next(((unit, size) for unit, size in units if seconds >= size), units[-1])
    count = int(seconds // size)
    return f"{count} {unit}" + ("" if count == 1 else "s")


class _Event(NamedTuple):
    elapsed: float
    at: datetime.datetime


class ListenerHealth(pydantic.BaseModel):
    """What one listener's pubsub stream has been doing, for `/admin/server-status`.

    asfpy reconnects underneath the listener without a word, so nothing tells this model while
    the stream is away: what the page shows is computed when it is rendered, against how long
    the listener has been waiting on the stream. The counts are of the last day.

    A model rather than a dataclass because the page renders it the way it renders
    `RuntimeStatus` beside it - a loop over `model_dump()`, in field order, so a field added
    here needs no template edit and a field renamed cannot silently render blank.
    """

    _state: str = pydantic.PrivateAttr("not started")
    _heard: _Event | None = pydantic.PrivateAttr(None)
    # since when the listener has been waiting on the stream, rather than on its own work
    _waiting_since: float | None = pydantic.PrivateAttr(None)
    _reconnects: collections.deque[_Event] = pydantic.PrivateAttr(default_factory=collections.deque)
    _catch_ups: collections.deque[_Event] = pydantic.PrivateAttr(default_factory=collections.deque)
    _last_error: str | None = pydantic.PrivateAttr(None)
    _last_catch_up_error: str | None = pydantic.PrivateAttr(None)

    @pydantic.computed_field
    @property
    def state(self) -> str:
        if self._state in ("connecting", "connected") and self._waiting_since is not None:
            quiet = _elapsed() - self._waiting_since
            if quiet > _STREAM_SILENCE_SECONDS:
                return f"silent for {_duration(quiet)}"
        return self._state

    @pydantic.computed_field
    @property
    def last_payload(self) -> datetime.datetime | None:
        return self._heard.at if self._heard else None

    @pydantic.computed_field
    @property
    def reconnects_last_24h(self) -> int:
        return _in_window(self._reconnects)

    @pydantic.computed_field
    @property
    def last_reconnect(self) -> str | None:
        if not self._reconnects:
            return None
        last = self._reconnects[-1]
        return f"{_duration(_elapsed() - last.elapsed)} ago ({last.at:%Y-%m-%d %H:%M:%S} UTC)"

    @pydantic.computed_field
    @property
    def last_error(self) -> str | None:
        return self._last_error

    @pydantic.computed_field
    @property
    def catch_ups_last_24h(self) -> int:
        return _in_window(self._catch_ups)

    @pydantic.computed_field
    @property
    def last_catch_up_error(self) -> str | None:
        return self._last_catch_up_error

    def connecting(self) -> None:
        self._state = "connecting"
        self._waiting_since = _elapsed()

    def arrived(self) -> None:
        self._state = "connected"
        self._heard = _Event(_elapsed(), _now())
        self._waiting_since = self._heard.elapsed

    def handled(self) -> None:
        """The listener is back to reading the stream; the time it spent on a payload was not
        the stream's silence."""
        self._waiting_since = _elapsed()

    def reconnected(self, reason: str) -> None:
        """A break the listener noticed, whether or not the connection is back by now."""
        self._last_error = reason
        _record(self._reconnects)

    def disconnected(self, reason: str) -> None:
        self._state = "reconnecting"
        self.reconnected(reason)

    def stopped(self) -> None:
        self._state = "stopped"

    def catching_up(self) -> None:
        self._state = "catching up"

    def caught_up(self) -> None:
        _record(self._catch_ups)
        self._last_catch_up_error = None
        self._back_from_catching_up()

    def catch_up_failed(self, reason: str) -> None:
        self._last_catch_up_error = reason
        self._back_from_catching_up()

    def _back_from_catching_up(self) -> None:
        # a catch-up runs on a payload that arrived, so the connection it interrupted is up
        self._state = "connected"
        self.handled()


def _record(events: collections.deque[_Event]) -> None:
    """Add one now, and drop what has aged out of the window so the deque stays a day long."""
    events.append(_Event(_elapsed(), _now()))
    while events and events[-1].elapsed - events[0].elapsed > _HEALTH_WINDOW_SECONDS:
        events.popleft()


def _in_window(events: collections.deque[_Event]) -> int:
    now = _elapsed()
    return sum(1 for event in events if now - event.elapsed <= _HEALTH_WINDOW_SECONDS)


_HEALTH: dict[str, ListenerHealth] = {}


def health() -> dict[str, ListenerHealth]:
    """Each listener's health by its name, in the order the listeners were made."""
    return dict(_HEALTH)


Handler = Callable[[dict[str, Any]], Awaitable[None]]
CatchUp = Callable[[], Awaitable[None]]


class PubSubListener:
    """One subscription to pubsub.apache.org, kept open for as long as the app is serving.

    Every service that hears pubsub has one of its own, and each is a connection: BAT for svn
    commits and ldap changes, and each consumer of the board records feed for that topic. A
    service moved out of BAT takes its listener with it.

    `catch_up` is what the service does when the stream has been away and may not have carried
    everything: BAT takes its working copies to head, a feed consumer reads the publication log.
    `handle` is given each payload but the keepalives; without one, every payload is a catch-up,
    which is what an announcement on a feed is - what it announces is read from the log.
    """

    def __init__(self, name: str, server: PubSubConfig, topics: str, handle: Handler | None, catch_up: CatchUp) -> None:
        self.name = name
        self.server = server
        self.topics = topics
        self._handle = handle
        self._catch_up = catch_up
        # one row per name for the life of the process: an app made again in the same process, as
        # the test suite does, reports on the row its predecessor had
        self.health = _HEALTH.setdefault(name, ListenerHealth())

        # the stream has been away, and what was published while it was is a thing this service
        # has not been told about. Cleared by a catch-up that succeeds, and only by that.
        self._missed_events = False
        self._last_catch_up: float | None = None
        # when the stream last said anything, on the monotonic clock
        self._heard_at: float | None = None

    async def start(self) -> None:
        """Listen to incoming pubsub messages for as long as the app is serving.

        `asfpy.pubsub.listen` reconnects from every way a connection ends - a hang-up, a reset,
        a timeout, a non-200, EOF - and resumes from the cursor of the last payload it yielded,
        so the server replays what was published in between. That cursor lives inside the one
        call, so this loop restarting `listen` is the rare path and not the reconnect.

        What it is for is whatever still escapes `listen`. A task that ended on anything else would
        leave the process serving with nothing heard on these topics: Quart logs the error of a
        background task, once, and does not start it again (#370).
        """
        _LOGGER.info("Starting the %s pubsub listener with topics: %s", self.name, self.topics)

        try:
            while True:
                self.health.connecting()
                await self._listen_until_it_fails()
                await asyncio.sleep(_RESTART_DELAY)
        except asyncio.CancelledError:
            # the app is shutting down, which is the one way out of the loop - from either the
            # stream or the sleep, so it is caught out here where both of them pass through
            self.health.stopped()
            raise

    async def _listen_until_it_fails(self) -> None:
        """Payloads from `asfpy.pubsub.listen`, until something escapes it or it returns.

        That is returned from rather than raised out of: the caller's only answer to it is to
        call `listen` again.
        """
        received = 0

        try:
            async for payload in asfpy.pubsub.listen(
                os.path.join(self.server.url, self.topics),
                username=self.server.user,
                password=self.server.passwd,
            ):
                if isinstance(payload, dict):
                    received += 1
                    self._note_arrival()
                    await self._catch_up_if_events_were_missed()
                    await self._process_payload(payload)

                    # neither the handler nor a catch-up before it is time the stream was quiet.
                    # Without this the next payload is charged for both, and a busy stream - an
                    # ldap burst, each payload a roster reload - reads as a run of breaks and
                    # catches up on each of them, on a connection that never went anywhere.
                    self._heard_at = _elapsed()
                    self.health.handled()
        except Exception as ex:
            # a new call to listen() starts without the cursor, so what is published before it
            # connects is replayed by nothing
            self._missed_events = True
            # counted here, so the wait before the restart is not counted again as a silence
            self._heard_at = None
            self.health.disconnected(f"{type(ex).__name__}: {ex}")
            _LOGGER.error(
                "%s pubsub listener failed after %s payload(s), restarting it", self.name, received, exc_info=ex
            )
        else:
            # listen() loops forever at the pinned asfpy, but the pin follows its main branch
            self._missed_events = True
            self._heard_at = None
            self.health.disconnected("listen() returned")
            _LOGGER.warning("%s pubsub listener returned after %s payload(s), restarting it", self.name, received)

    def _note_arrival(self) -> None:
        """Stamp the stream as alive, and notice a silence that only a reconnection explains.

        asfpy reconnects by itself, most often on its own 11-second inactivity timeout, and the
        `async for` never ends - the silence is the only evidence of it there is. Usually the
        cursor it resends means the server replays the gap, but a cursor the server does not hold
        replays nothing, and it says nothing about it: pubsub.apache.org keeps the last 25000
        payloads across every topic (p6, `modules/pypubsub/templates/pypubsub.yaml.erb`), and
        pypubsub issues new cursors when it restarts, so no cursor from before one is found.
        """
        previous = self._heard_at
        self._heard_at = _elapsed()
        self.health.arrived()

        if previous is None:
            return

        silence = self._heard_at - previous
        if silence > _STREAM_SILENCE_SECONDS:
            _LOGGER.warning("the %s pubsub stream said nothing for %.0f seconds", self.name, silence)
            self._missed_events = True
            self.health.reconnected(f"silent for {_duration(silence)}")

    async def _catch_up_if_events_were_missed(self) -> None:
        """Catch up once the stream is carrying payloads again.

        Waiting for a payload rather than catching up between connections is the point: what
        arrives on a connection that is open cannot be missed by the catch-up that follows it.
        """
        if not self._missed_events:
            return

        if self._last_catch_up is not None and _elapsed() - self._last_catch_up < _MIN_SECONDS_BETWEEN_CATCH_UPS:
            # `_missed_events` stays set, so this is a wait rather than a skip. BAT's catch-up is a
            # working copy update per data source and a roster reload, and a connection that
            # flaps would otherwise run one per cycle.
            return

        _LOGGER.info("the %s pubsub stream was away, catching up on what it did not carry", self.name)
        await self._run_catch_up()

    async def _run_catch_up(self) -> None:
        self._last_catch_up = _elapsed()
        self.health.catching_up()
        try:
            await self._catch_up()
        except Exception as ex:
            # armed on purpose: a catch-up that failed has not caught up, and what it was for is not
            # going to arrive by any other route. Not worth the stream, though - dropping the
            # connection would lose the events still coming in on it.
            self._missed_events = True
            self.health.catch_up_failed(f"{type(ex).__name__}: {ex}")
            _LOGGER.error("%s: catching up failed", self.name, exc_info=ex)
            return

        self._missed_events = False
        self.health.caught_up()

    async def _process_payload(self, payload: dict[str, Any]) -> None:
        _LOGGER.debug("PUBSUB %s: %s", self.name, payload)

        # ignore the pubsub 'stillalive' messages
        if "stillalive" in payload:
            return

        if self._handle is None:
            await self._run_catch_up()
            return

        try:
            await self._handle(payload)
        except Exception as ex:
            _LOGGER.error("%s: encountered exception during processing of pubsub payload", self.name, exc_info=ex)
