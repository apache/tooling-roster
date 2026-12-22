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

"""The one world every reading of the app is taken in: the fixture, a fixed clock, and the same readers.

Everything here is a pin rather than a normalisation - something that would vary between two runs,
fixed before it can, so that nothing the app says has to be rewritten after it said it. What cannot be
pinned is in `normalise.py`, each with the reason.
"""

from __future__ import annotations

import dataclasses
import datetime
import importlib
import importlib.util
import os
import pathlib
import subprocess
import sys
from typing import Any

import time_machine

NOW = datetime.datetime(2025, 4, 1, 12, 0, tzinfo=datetime.UTC)
"""The wall clock, for everything that reads it."""

HASH_SEED = "0"
"""What `PYTHONHASHSEED` must be. A set of strings iterates in an order the hash seed decides, which is
drawn at random for each process unless the environment fixes it - and a set serialised as it iterates
would then be another answer on every run."""

PYTHON_VERSION = "3.x"
"""What the server status page says the interpreter is: the record is of the app, and two runs of the
same commit on two machines, or on one machine a patch release apart, must record the same thing."""

SERVICE_KEY_SEED = bytes(range(32))
"""The seed of the roster's signing key. The ring makes a key at random where its directory holds none
(`asfauthz.service_identity.keys`), and every recording starts from an empty state directory, so
`/.well-known/jwks.json` would otherwise publish another key on every run."""

SERVICES = "http://127.0.0.1:1"
"""Where the suite's configuration says each service the app asks answers (tests/conftest.py, `services`): nothing
listens there, and the record answers what the app asks them in process (`answer_for_the_services`)."""

FILES = pathlib.Path(__file__).resolve().parent.parent / "data" / "wc"
"""The fixture's files, laid out as the roster's working copy is: committee-info and podlings.xml."""

VERSION = "v0.0.0.dev0-snapshot"
COMMIT = "0000000"
"""What the build says it is (`app.version`). Read from git, so it is another answer on every commit."""

STATIC_ASSETS = pathlib.Path(__file__).resolve().parent / "static-assets"
"""A built bundle's stand-in: a manifest and the files it names, so that a page links the same names
whether or not `make build` has run in the checkout - a build names its bundles by content hash."""


@dataclasses.dataclass(frozen=True)
class Reader:
    """Somebody reading the app, as the session OAuth would give them, and the roles the test login grants."""

    name: str
    uid: str | None
    pmcs: tuple[str, ...] = ()
    """The session's committees, as LDAP would give them to OAuth."""
    roles: tuple[str, ...] = ()
    """What the test login grants the session (`/e2e/login/<uid>?roles=`): the roles the reader holds wherever the
    app's configuration says they hold them too, and wherever it does not."""
    is_member: bool = True
    is_root: bool = False


READERS: tuple[Reader, ...] = (
    Reader("anonymous", None),
    # signed in, and holding no role here
    Reader("signed-in", "dan"),
    # the Secretary
    Reader("secretary", "ada", roles=("secretary",)),
    # an admin, and on the Tooling PMC by the session
    Reader("admin", "eve", pmcs=("tooling",), roles=("admin",)),
    # infrastructure root and nothing else - not a member, on no committee - so that what `isRoot` alone
    # opens is answered to somebody
    Reader("root", "rootonly", is_member=False, is_root=True, roles=("admin",)),
)


@dataclasses.dataclass
class Clients:
    """A test client per reader, every one signed in before any of them reads anything."""

    app: Any
    by_reader: dict[str, Any]
    signed_in: dict[str, tuple[Any, ...]] = dataclasses.field(default_factory=dict)
    """What each reader was when signed in: the session's flags, and the roles the test login granted it."""


def _imported(name: str, *, absent: frozenset[str]) -> Any:
    """The module `name`, or None where the app does not have it yet: where the import fails for a module in `absent`
    alone. Any other import that fails inside it is raised - a step that skips itself for that would look like one
    with nothing to do."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as missing:
        if missing.name in absent:
            return None
        raise


def _roles_module() -> Any:
    # by name, so that the type checker asks nothing of a module the app may not have
    return _imported("app.roster.roles", absent=frozenset({"app.roster", "app.roster.roles"}))


def hold_the_roster_s_roles(monkeypatch: Any) -> None:
    """Each reader's roles where the app reads them from the directory and its own bodies (`app.roster.roles`): the
    Secretary's and the admin's, as the test login grants them, and every reader known. Held, not read again: the
    app's `refresh` would read the Secretaries from the fixture's bodies, at startup in a task of its own and after
    each change - another Secretary, at a moment that differs from run to run. An app without that module gives the
    roles by its configuration and the test login alone, and holds nothing here."""
    roles = _roles_module()
    if roles is None:
        return
    held = {
        role: frozenset(reader.uid for reader in READERS if role in reader.roles) for role in ("secretary", "admin")
    }
    known = frozenset(reader.uid for reader in READERS if reader.uid is not None)
    monkeypatch.setattr(roles, "_READ", roles._Read(admins=held["admin"], secretaries=held["secretary"], known=known))

    async def held_still() -> None:
        return None

    monkeypatch.setattr(roles, "refresh", held_still)


def checked_out(root: pathlib.Path) -> pathlib.Path:
    """The fixture's files (`FILES`) in a repository under `root`, checked out as a deployment lays the roster's
    working copy out - each part on its own - and where: `roster.working_copy`. The record names the directory
    (`normalise.name_the_directories`). svn keeps the import's author, which is set here, and its time, which is not:
    the app reads both after an update (`app/data_source.py`), and no answer of the record shows either today - one
    that comes to will differ from run to run until the time is pinned too."""
    repo = root / "repo"
    root.mkdir(parents=True, exist_ok=True)
    _svn("svnadmin", "create", str(repo))
    _svn("svn", "import", "-q", "--username", "behaviour", str(FILES), f"file://{repo}", "-m", "the fixture's files")
    copy = root / "working-copy"
    for part in ("committers", "incubator"):
        _svn("svn", "checkout", "-q", f"file://{repo}/{part}", str(copy / part))
    return copy


def _svn(*args: str) -> None:
    """svn, or svnadmin; where it fails, what it said is the error's."""
    done = subprocess.run(args, check=False, capture_output=True, text=True)
    if done.returncode:
        raise RuntimeError(f"{' '.join(args)}: {done.stderr.strip()}")


def answer_for_the_services(monkeypatch: Any) -> None:
    """What the roster asks the board records feed and the directory, answered here, where the app has their clients
    (`app.actions.board_record_client`, `app.directory.client`): the record serves neither, and every request off the
    process is refused (`leaving.py`). The feed has published nothing and recorded no decision. The directory knows
    each reader, named as the test login names them, and answers the admin groups with the readers who hold admin.

    A call this does not answer fails the test that made it (`conftest.nothing_leaves`). Four of these answers reach
    nothing the record shows yet, and so are not checked by it: `known`, which only a write asks, and the record runs
    none (`scenarios.STEPS`); `group_members`, which only reading the roles again asks, and those are held
    (`hold_the_roster_s_roles`); and `document` and `appointments_since`, which only a publication leads to."""
    feed = _imported(
        "app.actions.board_record_client", absent=frozenset({"app.actions", "app.actions.board_record_client"})
    )
    if feed is not None:

        async def nothing_published(*_args: Any, **_kwargs: Any) -> list[Any]:
            return []

        async def no_document(*_args: Any, **_kwargs: Any) -> None:
            return None

        monkeypatch.setattr(feed, "publications", nothing_published)
        monkeypatch.setattr(feed, "document", no_document)
        monkeypatch.setattr(feed, "decisions_since", nothing_published)
        monkeypatch.setattr(feed, "appointments_since", nothing_published)
    directory = _imported("app.directory.client", absent=frozenset({"app.directory", "app.directory.client"}))
    if directory is not None:
        people = {
            reader.uid: directory.Person(uid=reader.uid, name=f"Named {reader.uid}", mail=(f"{reader.uid}@apache.org",))
            for reader in sorted(READERS, key=lambda reader: reader.uid or "")
            if reader.uid is not None
        }
        admins = sorted(reader.uid for reader in READERS if reader.uid is not None and "admin" in reader.roles)

        async def known() -> dict[str, Any]:
            return dict(people)

        async def find(uid: str) -> Any:
            return people.get(uid)

        async def group_members(group: str) -> list[str]:
            if group not in directory.ADMIN_GROUPS:
                raise ValueError(f"not an admin group: {group}")
            return admins

        monkeypatch.setattr(directory, "known", known)
        monkeypatch.setattr(directory, "find", find)
        monkeypatch.setattr(directory, "group_members", group_members)


def _standing(reader: Reader) -> Any:
    """The roles the app's own source gives the reader, where the app reads them itself (`app.roster.roles`)."""
    roles = _roles_module()
    if roles is None or reader.uid is None:
        return None
    holding = roles.RosterSource().holding(reader.uid)
    return None if holding is None else sorted(str(role) for role in holding.roles)


async def _session(app: Any, client: Any) -> Any:
    async with client.session_transaction() as session:
        stored = session.get(app.app_id) or {}
        return {key: stored.get(key) for key in ("uid", "isMember", "isChair", "isRoot", "pmcs", "metadata")}


async def sign_in_as(app: Any, client: Any, reader: Reader) -> None:
    """The test login for `reader`, switched on for the one request where the run has it off - the readers
    are read as production answers them, which has no test login."""
    was = os.environ.get("ROSTER_E2E")
    os.environ["ROSTER_E2E"] = "1"
    try:
        response = await client.get(f"/e2e/login/{reader.uid}?roles={','.join(reader.roles)}")
    finally:
        if was is None:
            del os.environ["ROSTER_E2E"]
    assert response.status_code in (200, 302), f"test login of {reader.uid}: {response.status_code}"
    # the test login says everyone is a member and nobody is root or on a committee: say what OAuth would
    async with client.session_transaction() as session:
        stored = dict(session[app.app_id])
        stored.update(isMember=reader.is_member, isRoot=reader.is_root, pmcs=list(reader.pmcs))
        session[app.app_id] = stored


async def log_in_everyone(app: Any) -> Clients:
    clients = Clients(app, {})
    for reader in READERS:
        client = app.test_client()
        if reader.uid is not None:
            await sign_in_as(app, client, reader)
        clients.by_reader[reader.name] = client
    for reader in READERS:
        if reader.uid is not None:
            client = clients.by_reader[reader.name]
            clients.signed_in[reader.name] = (_standing(reader), await _session(app, client))
    return clients


async def who_changed(clients: Clients) -> list[str]:
    """Each reader whose roles or session are no longer what sign-in gave them."""
    changed = []
    for reader in READERS:
        if reader.uid is None:
            continue
        client = clients.by_reader[reader.name]
        now = (_standing(reader), await _session(clients.app, client))
        if now != clients.signed_in[reader.name]:
            changed.append(f"{reader.name}: signed in as {clients.signed_in[reader.name]}, now {now}")
    return changed


async def sign_in_again(clients: Clients) -> None:
    """Every reader signed in as before, after something signed one of them out."""
    for reader in READERS:
        if reader.uid is not None:
            await sign_in_as(clients.app, clients.by_reader[reader.name], reader)


async def assert_everyone_is_who_they_signed_in_as(clients: Clients) -> None:
    """Every reader's roles and session as sign-in left them.

    A request that signs a reader out, or changes who holds a role, would have every answer after it
    recorded for somebody other than the reader it is filed under. Asked at the end of every part, so
    that one does not pass as a difference in behaviour, or as none."""
    changed = await who_changed(clients)
    assert not changed, "a reader is no longer who they signed in as:\n" + "\n".join(changed)


def pin_the_clock() -> Any:
    """Every reading of the wall clock, `datetime.now()` and `time.time()` alike, answers `NOW` and does
    not move. Monotonic time is left alone, so a timeout still runs out."""
    return time_machine.travel(NOW, tick=False)


def pin_the_service_key() -> None:
    """The roster's signing key, from `SERVICE_KEY_SEED`, in the file the ring would have made at `NOW`: the newest
    key and not yet old, so the ring signs with it and publishes it rather than make one of its own. An app that
    signs nothing - without asfauthz's service identity - has no ring, and nothing is put in place."""
    # by name, as the roles above: the app may not have them yet. Only asfauthz itself absent counts as that.
    service_callers = _imported("asfauthz.quart.service_callers", absent=frozenset({"asfauthz"}))
    identity = _imported("asfauthz.service_identity", absent=frozenset({"asfauthz"}))
    if service_callers is None or identity is None:
        return
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    directory = service_callers.ring(identity.ROSTER)._directory
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    pem = Ed25519PrivateKey.from_private_bytes(SERVICE_KEY_SEED).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    path = directory / f"{NOW.strftime(identity.keys._STAMP)}.pem"
    path.write_bytes(pem)
    path.chmod(0o600)


def pin_the_build(monkeypatch: Any) -> None:
    """The version and commit the footer states (`app.version`), which a page reads from the module as it renders.
    Nothing to pin in an app that states none."""
    if importlib.util.find_spec("app.version") is None:
        return
    version = importlib.import_module("app.version")
    monkeypatch.setattr(version, "VERSION", VERSION)
    monkeypatch.setattr(version, "COMMIT", COMMIT)


def pin_the_assets(monkeypatch: Any) -> None:
    """The fixture's asset manifest and files, whether or not a real build sits in the checkout: a build
    names its bundles by content hash, and which build a page links to is not the app's behaviour.

    The manifest is pinned in whichever module holds its path, not by that module's own path, so that
    moving the page shell's helpers moves nothing here."""
    import app.client as client

    monkeypatch.setattr(_the_module_holding("_MANIFEST_PATH"), "_MANIFEST_PATH", str(STATIC_ASSETS / "manifest.json"))
    monkeypatch.setattr(client.CLIENT, "static_folder", str(STATIC_ASSETS))


class _Stopped:
    """A `time` module whose monotonic clock does not move."""

    @staticmethod
    def monotonic() -> float:
        return 1000.0


class _Instead:
    """A module, with some of its functions answered otherwise."""

    def __init__(self, module: Any, **instead: Any) -> None:
        self._module, self._instead = module, instead

    def __getattr__(self, name: str) -> Any:
        return self._instead[name] if name in self._instead else getattr(self._module, name)


def _the_module_holding(name: str) -> Any:
    """The one module of app/ that holds `name`, wherever it has moved to - found by what it holds rather
    than imported by its path, so that moving it into a package moves nothing here. Loud where none or
    several do: a pin that finds nothing to pin pins nothing."""
    holders = [
        module
        for key, module in sorted(sys.modules.items())
        if key.startswith("app.") and module is not None and name in vars(module)
    ]
    if len(holders) != 1:
        raise RuntimeError(
            f"{len(holders)} modules of app/ hold {name} ({[m.__name__ for m in holders]}); the pin wants one"
        )
    return holders[0]


def pin_the_server_status(monkeypatch: Any) -> None:
    """The server status page's start, its uptime and the interpreter it names. The start is read when the
    module is imported, which in a worker is whenever the first test built an app; the uptime is read from
    the monotonic clock, which the wall-clock pin leaves running; and the interpreter is the machine's.
    Pinned once the app has imported its routes."""
    import platform

    status = _the_module_holding("_STARTED_AT")
    monkeypatch.setattr(status, "_STARTED_AT", NOW)
    monkeypatch.setattr(status, "_STARTED", _Stopped.monotonic())
    monkeypatch.setattr(status, "time", _Stopped)
    monkeypatch.setattr(status, "platform", _Instead(platform, python_version=lambda: PYTHON_VERSION))


SEED = 0


def seed_the_shuffle() -> None:
    """Python's own `random`, seeded at the start of every part and of every write scenario's step, so that
    each draws the same whatever ran before it in the same process."""
    import random

    random.seed(SEED)
