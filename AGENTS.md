# AGENTS.md

Operating rules for AI coding agents working in this repository (the Roster,
which replaces the roster pages of Whimsy). Claude Code loads this file and
`AGENTS.shared.md` via `CLAUDE.md`; other agents read them directly.

**Read [AGENTS.shared.md](AGENTS.shared.md) first.** It holds the rules that every
Tooling repository shares - the container wrappers, worktrees, the quality ratchet,
what the app answers, the pull request and review rules - and it comes from
[apache/tooling-devkit](https://github.com/apache/tooling-devkit). This file adds
the project shape and the rules that are only this repository's, and cannot make a
shared rule weaker. An issue or pull request number cited in the shared file is the
kit's or tooling-agenda's, not this repository's.

For full environment setup see [CONTRIBUTING.md](CONTRIBUTING.md), and for the
end-to-end harness see [e2e/README.md](e2e/README.md). When something behaves
strangely - a pull request with no checks, a suite that fails a different spec each
run - look in [docs/troubleshooting.md](docs/troubleshooting.md) before
investigating it fresh. If any instruction here conflicts with an explicit request
from the user, ask before overriding it.

What the roster owns, the events it sends and receives, and the order of the work are in
[apache/tooling-migration](https://github.com/apache/tooling-migration) (`target-architecture.md`
and `plan.md`). Change what the roster does by changing that plan, never as a side effect of a
feature.

## Non-negotiables of this repository

- **The roster holds personal data, and nothing here may leak it.** It holds the
  names, uids and addresses of real people, and this repository is public. Logs,
  telemetry, error messages and test output never contain a person's name or
  address. Fixtures are synthetic - never a real person, not even redacted - so a
  dev instance and the test suites never need production data. The behaviour record
  is made from the fixtures, and its difference is a CI artifact and a step summary
  that anybody can read, so it publishes whatever the fixtures hold. Every route that
  reads the roster is role-gated, not only the ones that change it.
- **Before any interface change, read the design book *and* load the
  `frontend-design` skill.** Both, together, every time.
  [`docs/design-book.html`](docs/design-book.html) is the design system this
  tool shares with BAT — the chip
  vocabulary, the colour and type tokens, the component set, the keyboard
  model — and the skill is how to make well the choices the book leaves open.
  Neither is enough alone: the book by itself yields a change that is
  consistent and characterless, the skill by itself yields a good idea phrased
  in the wrong vocabulary. Read the chapter that covers what you are touching
  before you touch it, and follow
  [CONTRIBUTING.md](CONTRIBUTING.md#design-changes) for which changes may just
  be built, which need a line in the PR description, and which need an issue and
  a change to the book. The book is a file of the kit: a change to it is made in
  apache/tooling-devkit and synced here.

The shared non-negotiables are in AGENTS.shared.md. Where it names a `make` target this repository does not
have yet (`make container-test-fast`: the fast stage of `scripts/ci/fast_stage.py` is in the kit, and nothing
here runs it), use `make container-pytest` for the question you have.

## Project shape

| Layer | Technology | Location |
| ----- | ---------- | -------- |
| Backend | Python 3.14+ / Quart (async) via `asfquart` | `app/` |
| Frontend | Svelte 5 runes / TypeScript / Vite, islands in Jinja pages | `assets/src/`, `app/client/templates/` |
| Database | SQLite / SQLModel / Alembic | `app/db/` |

- Pages: routes in `app/client/routes.py`, templates in `app/client/templates/`,
  each Svelte island an entry in `assets/src/js/pages/` (and in the `input` list
  of `assets/vite.config.js`).
- The roster: `app/roster/`, moved from apache/tooling-agenda (docs/roster.md). Its routes are in
  `app/roster/api/`, on the shared `API` blueprint of `asfauthz.quart.api`, and `app/api/__init__.py` imports
  them; the scaffold's own API routes are under `app/api/routes/`, each imported in `app/api/routes/__init__.py`,
  or its routes do not exist. What it does besides answering a request is `app/tasks.py`.
- The services it asks: the directory (`app/directory/client.py`) and the board records feed
  (`app/actions/board_record_client.py`), each over HTTP alone - BAT's clients, trimmed to the roster's calls.
  Keep each call answering what BAT's does: the two are one contract, changed in both repositories.
- Roles: `asfauthz.roles.Role` (`app/models/role.py`), which the roster reads itself (`app/roster/roles.py`) and
  `app/access.py` registers with asfauthz, beside the test login's while `ROSTER_E2E` is set. Who may do what is
  each route's own rule, as it was in BAT: the record - bodies, uids, history - is read by anyone signed in and by
  the services each route names (`callable_by`), and the org chart and the projects by anyone (`public`); a change
  to a body is the body's chair's, its members' or the Secretary's, which the route asks the record
  (`_who_may_change`); and what is an admin's or the Secretary's alone carries `require_role(..., to="...")`. A
  route that answers a name or an address - the invitations - answers the PMC's members and the Secretary alone.
- Database: the roster's tables are in `app/roster/tables.py`, on `DBBase` (`app/db/models.py`), with a
  sequential Alembic migration (`0001`, `0002`, ...) in `app/db/migrations/versions/`; migrations auto-apply on
  startup, and startup refuses to serve when the tables and the migrated schema disagree. Revisions 0001 to 0007
  are BAT's own for the roster, so a database BAT made is at head here: do not change one.
- Admin pages: `app/admin/`, for the Admin role alone.
- Frontend: components in `assets/src/js/components/`, pure logic in
  `assets/src/js/libs/`. Use Svelte 5 runes (`$state`, `$derived`, `$props`).

### Rules that live where the code does

Two things are true only once you are in a particular directory, and each is
written down there rather than here. Claude Code loads one when it touches that
directory; anything else should read the file named below before changing what is
in it.

| Where | What it holds |
| ----- | ------------- |
| [assets/AGENTS.md](assets/AGENTS.md) | where components go, the Documentation page, both test layers, and the traps BAT already hit |
| [e2e/README.md](e2e/README.md) | the end-to-end harness: the test login, the one shared server, and what is absent outside a secure context |

This file is the contract; those are the detail. A rule that applies everywhere
belongs here, and one that applies to a directory belongs in it — where it is read
by whoever is about to break it, and not by everybody else.

## Changing the UI requires tests

Both layers: **vitest** unit tests alongside the code in `assets/src/`, and
**Playwright** end-to-end tests in `e2e/tests/` for the user-facing flow. CI runs
them as the `frontend` and `e2e` jobs, and a UI change without matching test
updates is incomplete. [assets/AGENTS.md](assets/AGENTS.md) has the rest.

## Adding tables to the DB

The bodies and who is on them - by name and uid - are the record, which any ASF member, PMC chair or root reads on
the pages and through the routes (`require_authorized`), as on BAT's committee pages; the Foundation publishes the same on Whimsy and
projects.apache.org. What is private is everything else of a person: an address, an invitation, what the files
write beside a name. That is the Secretary's and, for an invitation, the PMC's alone. Admin - the Tooling PMC and
infra root - keeps the tool running and is never sent it: not shown, and not selected or serialised either, so it
does not travel over the wire to them.

The admin data browser (`/admin/data`, `app/admin/routes.py`) shows a table only
where `BROWSABLE` lists it, and only the columns listed there: a browser read from the metadata would show a
person's address, or the whole of a body's document, the moment its model existed. Each new
table goes into `BROWSABLE`, with no column holding personal
fields, or into `NOT_BROWSABLE`, in the pull request that adds it -
`tests/test_admin_data.py` fails until it does.
