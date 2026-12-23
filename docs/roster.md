# The roster service

Which bodies the Foundation has and who is in them, kept by a service that does nothing else. It moved here from
BAT (apache/tooling-agenda, `app/roster/`), where it was written to be moved out, and runs in a process of its own
("How it runs", below). It reads the board's decisions from the [board records feed](https://github.com/apache/tooling-agenda/blob/main/docs/board-records-feed.md),
which BAT core serves, and publishes what changes in it for the [directory](https://github.com/apache/tooling-directory)
to carry into LDAP. [People records](https://github.com/apache/tooling-agenda/blob/main/docs/people-records.md) is the design it is built towards, with the directory and
BAT core.

## The record

One document per body - a committee, an office or the board, current or ended - and an index beside
them. A person is a uid and never a name; a date is ISO. `app/roster/record.py` is the model and
[`schema/roster-1.4.json`](../schema/roster-1.4.json) the strict contract, which refuses keys it does
not know; [`schema/roster-1.json`](../schema/roster-1.json) is the permissive form a consumer holds
a document against to tell *malformed* from *newer than me*. The model holds the same rules the
strict schema states, and `tests/roster/test_roster_service.py` holds them to each other. 1.1 adds the
`board` kind (see "The board", below), 1.2 `office_since`: the day a committee became the office it is
now, where one resolution ended the one and created the other under its id (see "A committee that
becomes an office", below), 1.3 `mail`: where a body's mail goes, as committee-info.yaml's `:mail`
writes it, which names its private list before its site does (`app.roster.record.private_list`), and
1.4 `reports_to` and `reports_to_since`: the body an office reports to, and the day of the meeting that
set the line (see "Whom an office reports to", below).
`schema/roster-1.0.json` to `-1.3.json` are what those minors defined.

```yaml
schema: {major: 1, minor: 0}
id: arbustum
kind: pmc
name: Arbustum
chair: bt
established: 2002-01
site: https://arbustum.apache.org/
pmc:
  - {uid: bt, joined: 2001-01-01}
  - {uid: kbrown, joined: 2027-03-11, left: 2028-02-02}
committers:
  - {uid: rwest, joined: before-tracking}
```

`committers` absent means not tracked yet, which is not the same as a project with none.
`before-tracking` is reporter's `0`: a membership older than anybody's tracking of it.

## Two inputs

| Input | What it carries | Where |
| --- | --- | --- |
| the board records feed | establish, terminate (and merge), rename, chair, an office created and ended, and the line it reports on; office holders and board seats from the appointments | `app/roster/feed.py` |
| the write API | committers, dated; once of record, PMC members, site, description, comment | `app/roster/api/record.py` |

Both change the record through `app/roster/changes.py`, so a body established by the board and one
corrected by hand are the same kind of edit, and every change is logged in `rosterevent` with where
it came from and who made it. Every departure recorded through the API is dated - the one date no
snapshot can recover afterwards.

The write API is open to read for anyone signed in. Who may write depends on the write:

| Method | Path | | Who |
| --- | --- | --- | --- |
| `GET` | `/api/roster/record` | the index | anyone signed in |
| `GET` | `/api/roster/record?documents=true` | every body's document, current and ended, by id - what `record()` in `app/roster/client.py` answers | anyone signed in, the directory and BAT core |
| `GET` | `/api/roster/record/<id>` | one document | anyone signed in |
| `GET` | `/api/roster/record/<id>/people` | its chair or holder, PMC (the board's directors, for the board) and committers, current ones only - `committers` null where not tracked, a vacancy null | anyone signed in |
| `GET` | `/api/roster/officers` | every office's holder and every board and President's committee's chair: the officers who are not a PMC's chair | anyone signed in |
| `GET` | `/api/roster/people/<uid>` | what one person is on now, `{uid, director, offices, pmcs, committees, committers}`, each body by id and name - see "One person", below; 404 for a uid neither the record nor the directory knows, 503 for one the record does not name where the directory cannot be asked | anyone signed in |
| `GET` | `/api/roster/podlings` | every podling in the Incubator's register, incubating or not - see "What the rest of BAT reads", below; 503 where the register cannot be read | anyone signed in |
| `GET` | `/api/roster/projects` | `[{id, name, kind}]`, `kind` `pmc` or `podling`: every PMC under its id in the record, and every incubating podling, in name order - what a person may name on an ICLA; 503 where either cannot be read | anybody, without a session |
| `GET` | `/api/roster/orgchart` | `[{id, name, kind, holder, reports_to, basis}]`: the board, and every current office, board committee and President's committee, with whom each reports to and where that comes from - see "The org chart", below; 503 before the record is first read | anybody, without a session |
| `GET` | `/api/roster/aliases` | `{committees, offices, tlps}`, each `{id: name or [names]}`: aliases.yaml as the roster reads it - see "The alias table", below | anybody, without a session |
| `GET` | `/api/roster/bodies` | every body section 1 lists today, with its people by uid - see "What BAT core loads", below; 503 where committee-info cannot be read; `?recorded=true` for the record as last read | anyone signed in |
| `GET` | `/api/roster/changes?after=<id>&limit=<n>` | the change log after a cursor, `[{id, body_id, body_kind, body_name, change, uid, detail, source, by, publication, vote, at}]` in the order the roster made the changes, at most 1000 at a time - what the directory service reads, through `app/roster/client.py` | the Secretary, an admin |
| `POST` | `/api/roster/record/<id>/pmc` | `{uid, joined?}` - today where `joined` is left out | the Secretary, an admin, a PMC's chair |
| `DELETE` | `/api/roster/record/<id>/pmc/<uid>?left=` | today where `left` is left out | the Secretary, an admin, the member themselves - not the chair, and never the chair themselves, who resigns the chair first |
| `POST`, `DELETE` | `/api/roster/record/<id>/committers[/<uid>]` | the same, for committers | the Secretary, an admin, a PMC's chair |
| `PATCH` | `/api/roster/record/<id>` | `{site?, description?, comment?}` | the Secretary, an admin, a PMC's chair |
| `POST` | `/api/roster/record/<id>/resign` | `{uid?, left?}` - an office or a chair given up, left `notinavail`, or a seat on the board left on the day | the officer or director themselves; the Secretary or an admin for them, from the letter |
| `PUT` | `/api/roster/record/<id>/chair` | `{uid}` - a President's committee's chair; any other chair answers 409, being the board's to appoint | the President as the record has them, the Secretary, an admin |

A board committee changes by resolution and a President's committee by the President, as
committee-info.txt says of both: neither by its chair. Somebody appointed is somebody BAT knows,
never the vacancy - leaving a chair vacant is a resignation - and nothing is resigned from or
appointed to a body that has ended. A director who resigns from the board keeps any office they
hold, the Board Chair's included: the office is resigned on its own, and the bylaws' rules for who
may hold it are not the roster's to enforce. BAT gives the vacancy no roles: an office nobody holds
has no holder for BAT to mail or sign as.

Everything committee-info.txt carries - a PMC's members, a body's details, who holds an office or a
chair, the board - answers 409 until the roster is of record. A committer is the record's own from
the start. A vacancy is written `Vacant <notinavail@apache.org>` where the files have never written
one, and as they did where they have.

## One person

`GET /api/roster/people/<uid>` (`app/roster/person.py`, `app/roster/api/people.py`) answers what
the record has one uid on now, beside the directory's account of the same uid at
`/api/directory/people/<uid>`: one uid, and each service answers its own part of it. A body that has
ended is left out, and so is a membership that has.

```json
{"uid": "jorn",
 "director": {"joined": null},
 "offices": [{"id": "president", "name": "President", "kind": "executive-office"}],
 "pmcs": [{"id": "arbustum", "name": "Arbustum", "kind": "pmc", "joined": "2001-01-01", "chair": true}],
 "committees": [{"id": "concom", "name": "Conferences", "kind": "presidents-committee", "joined": null, "chair": false}],
 "committers": [{"id": "arbustum", "name": "Arbustum", "kind": "pmc", "joined": "before-tracking"}]}
```

- `director` is a seat on the board, null for none; the directors table has no dates, so `joined` is
  null until the feed seats somebody.
- `offices` holds no day: the record keeps who holds an office, not since when.
- `committees` are the board's and the President's committees, and an office's advisory committee,
  whose `kind` is the office's. A chair section 3 does not list is still their committee's chair, and the
  page says they chair it rather than that they sit on it.
- The chair of a board or President's committee is an officer, and `GET /api/roster/officers` lists them
  with the office holders. Here they stay under `committees`, on the committee's own row with `chair`:
  this answer is a list of bodies, one row each, and the record's body for them is the committee, not an
  office. `offices` is the offices the record holds as offices.
- A uid is somebody where the record names them anywhere, now or before - which is why one who left
  everything is answered with nothing rather than 404 - or where the directory has an account for them.
  Before the directory has read LDAP the record alone says, and the vacancy is nobody. The 404 is plain
  text, since it repeats the uid asked for.

**Directors, from two places.** `director` is the record's board: the `board` body, read from section 1
of committee-info.txt and seated by the feed. The Board of Directors table on Officers & Directors, its
Director label, and `GET /api/directors` read BAT's roster instead, whose directors are LDAP's `cn=board`
as the directory reads it (`Role.DIRECTOR`). The two agree once the directory has squared `cn=board` with
the record's seats (see the directory service's daily comparison); until it has, the person page follows
the record and the table follows LDAP.

The roster's page of a person, `/people/<uid>` (`app/client/routes.py`, `bodies.somebody`), answers the
house 404 by the same rule, and 503 where it cannot be said. The server names the person - the
directory's name, or the files', as a body's page names them - and the island asks this answer and draws
it, each body linked to its page. The LDAP groups are the directory's: the page links to the directory's
page of the person, at `directory.public_url`, and says where they are without a link where that is not
set. Every person a body's page, the home page and the islands name links to it. It is open to whom
the routes answer, a member, a PMC's chair or root (`require_authorized`), as every page here is. It
says nothing private: members.txt and the forms on file are Secretary records'.

## The board

The Board of Directors is one body, id `board`, kind `board`, its directors on `pmc`: a director
seated and one leaving are a membership beginning and ending like any other. It is read from a table
in committee-info.txt's section 1, after the officers:

```text
The ASF also has the following Directors:

NAME
----------
Heiðrós Halldórsson (halldor)
```

Each row is a name and a uid, at the start of the line and with no address. Whimsy reads every
indented line of section 1 (`ASF::Committee.parse_committee_info_nocache`,
`lib/whimsy/asf/committee.rb`): as a committee and its chair where it has an `@apache.org` address,
and, after the Executive Officers, as an office whether or not it has one - which its public
committee-info.json then lists. An unindented row is read by none of those scans.

- A row not written `Name (uid)` - indented, no uid, a capital in it - is refused: the roster will not
  read the files until it is fixed, and a write answers 409. Dropped, the director would read as
  having left. BAT's own writes before the flip keep it where it was.
- A file with no table has no board. Once the record has one, a file that loses the table - a heading
  mistyped, the table cut - is refused the same way rather than read as the board's end.
- The table has no dates. Reading it back keeps the day the feed seated a director, and a director
  who left and was seated again keeps the earlier term.

Seating a new board after the members' meeting is an svn edit of the table, read back like any other.
The feed seats a director the board appoints to fill a vacancy and unseats one who resigns, and
before the flip BAT's apply writes the same change into the table (`ChangeDirector`). Without a board
in the record, the feed's seat is refused, and the run says so.

## A committee that becomes an office

One resolution can end a PMC and establish the office that takes over its work under the same name,
so under the same id. The feed carries the two as one decision's `actions`, the termination first
(see docs/board-records-feed.md), and the roster lays them over a copy: a refusal of either keeps
neither.

The office does not replace the committee, it becomes it. `changes.take_over` turns the PMC
the same decision ended into an additional office, held by the new officer, and records the day as
`office_since`. Only where the termination hands the works to that office: a PMC sent to the Attic
and an office of its name created apart are still refused. The rest stays: `established` is still
when the committee began, and its site stays with it. Its PMC memberships end that day and stay as
history - the members may go on in the officer's committee, which the roster does not track. Laid
over the roster again, the decision changes nothing: the termination leaves an office alone.

```yaml
schema: {major: 1, minor: 2}
id: arbustum
kind: additional-office
name: Arbustum
holder: jdoe
established: 2002-01
office_since: 2026-11-18
```

In the files the two lives stay apart. committee-info.txt lists the office among the additional
officers and has no section 3 roster for it; committee-info.yaml keeps the committee, `:retired:`
the day it became the office - which is how the reader tells the two apart again: a retirement in
the yaml for an id the text file lists as an office is `office_since`, not the office ending. The
roster's own feed says the PMC ended, in the committee's kind, so its chair leaves `cn=pmc-chairs`.

## Whom an office reports to

From 2.1 the board records feed carries `reports_to` on a decision: the line the resolution set for the
office it is filed under, its `entity` (see "Whom an office reports to" in docs/board-records-feed.md).
The record keeps it on the office as `reports_to`, a body's id - `board` for the board, or the id of
another office, `president` for the President's - and beside it `reports_to_since`, the day of the
meeting that set it:

```yaml
schema: {major: 1, minor: 4}
id: assistantvicepresidentsecurity
kind: additional-office
name: Assistant Vice President, Security
holder: bayard
reports_to: security
reports_to_since: 2026-09-16
```

- **Set by the decision that creates the office, or by a later one that only moves it.** The roster lays
  a meeting's lines over the record once every decision's actions are laid over it
  (`reporting_lines.laid_over`), so an office a decision creates, or takes over from a PMC, has it, and
  so does one that already exists: `the office of "Vice President, Data Privacy" shall serve at the
  direction of the President`. An assistant created a resolution before its principal still reports to
  it. A decision the record refuses sets no line either: one vote adopted all of it.
- **The newest adopted decision is the line the record keeps.** A line from a meeting earlier than
  `reports_to_since` is not kept: a resolution carried out late publishes its meeting's whole record
  again, after a later meeting may have moved the line. The same line set again at a later meeting
  moves the day on. Within one meeting, the later decision has the last word. Nor is a line kept from a
  meeting before the office was created (`office_since`, else `established`): an office ended and created
  again under its id does not take its predecessor's lines.
- **A line the record cannot keep is not kept, and the run says so** (`not kept:` in its detail): for an
  office the record does not hold, or one that has ended; to anything but the board or a current office
  the record holds - the board always, as its id, and never a committee; to the office itself; and one
  that would close a loop, found by following the lines up from where it ends until the board, a body
  with no line, or an ended one. A line that would close a loop is tried again once the meeting's other
  lines are laid, so two offices can swap places in one meeting. It is not a refusal: the decision's
  actions are carried out all the same, and the apply's trial of the record once it is of record
  (`app.roster.trial`) does not set the resolution aside for it. A line the record already holds, from
  the same meeting, is not said again.
- **An office only.** The model and the strict schema both refuse `reports_to` on a committee or the
  board, and `reports_to_since` without `reports_to`.
- **The record's alone.** committee-info.txt has no line, so a reading of the files keeps the record's
  (`store._carry_over_body`) - unless the files list the body as a committee now, which has none. An
  office renamed by hand in the files takes every line that named it along to its new id
  (`changes.follow_rename`); the board's rename verb renames a PMC, which no line ends at.
- **A line to an id the record no longer holds as an office is taken off** (`changes.drop_unheld_lines`),
  whether its office is current or ended: after a reading of the files, where the files stopped listing
  it or list it as a committee now, and after a meeting is laid over the record, where its actions took
  it away - a PMC established under the id of an ended office. Each is logged in `rosterevent`, and the
  run says so.
- **What the org chart can rely on.** Every line ends at the board or at an office the record holds.
  Following the lines up from any office reaches the board, an office with no line, or an ended office -
  the chart stops at an ended office. A line to an ended office is never set, but an office that ends
  keeps the lines that name it, and its own: the lines through it need not end at the board, and a loop
  through it is not looked for, since a current line is not refused for an ended one.
- **Never on the roster's own feed.** A line set or moved is logged in `rosterevent`, and `rosterchange`
  has no kind for it: the directory acts on nothing it says, and raises on a kind it does not know
  (`What(change.change)` in `app/directory/write.py`).
- **Absent is not reporting to nobody.** An office created before 2.1, or worded so that no line is
  read, has none on the record.

### The org chart

`GET /api/roster/orgchart` (`app/roster/orgchart.py`, `app/roster/api/orgchart.py`; `client.orgchart`
in process) answers one entry for the board and one for each current office, board committee and
President's committee, the board first and the rest in name order:

```json
[{"id": "board", "name": "Board of Directors", "kind": "board", "holder": null, "reports_to": null, "basis": "root"},
 {"id": "assistant-treasurer", "name": "Assistant Treasurer", "kind": "executive-office", "holder": "predovic", "reports_to": "treasurer", "basis": "default"},
 {"id": "brand", "name": "Brand Management", "kind": "presidents-committee", "holder": "pog", "reports_to": "president", "basis": "kind"},
 {"id": "recordsstewardship", "name": "Vice President, Records Stewardship", "kind": "additional-office", "holder": "thomasfisher", "reports_to": "board", "basis": "resolution"}]
```

- **`basis` says where the line comes from.** `resolution` is the record's `reports_to`, which a board
  decision set. Where the record has none, the line the body's kind gives it is `kind`, worked out on
  every read and never stored: an executive office reports to the board, a board committee to the board,
  and a President's committee to the President. An assistant - an office whose name begins with the word
  `Assistant`, in any case: the Assistant Treasurer, the Assistant Secretary, Assistant V.P. Legal Affairs -
  and an additional office get no line by kind. Where no decision set one either, they have a line by
  `default`: an assistant to the body its name is the assistant of, after `Assistant`, `Assistant V.P.` or
  `Assistant Vice President,` - the Assistant Treasurer to the Treasurer - where the chart has a body of that
  name, and every other office to the board. The page draws a `default` line as it draws the others; the
  basis is how a reader of the data tells it from one a decision set. The board is `root`, and is there
  whether or not the record holds it, since every line may end at it.
- **Two lines end at no entry, and the page shows both as not on record.** A line the record keeps to an
  office that has since ended is `resolution`, its `reports_to` an id no entry has. A President's committee
  with no current President's office is `unknown`, with `reports_to` null: what is missing is the President's
  office, not the line.
- **A PMC is no entry**, nor is a body that has ended. The page shows the PMCs as one line under the board.
- **People by uid, as the record keeps them.** `holder` is an office's holder or a committee's chair,
  null for a vacancy and for nobody named. The Foundation's
  [leadership page](https://www.apache.org/foundation/leadership.html) lists the chairs of
  the board's and the President's committees by name; Officers & Directors at `/roster`, public too,
  names the offices' holders.
- **Open to anybody**, as `/roster` is, with `Cache-Control: public, max-age=300`: a line changes at a
  board meeting. A line is public once the Secretary applies the meeting that set it, before its minutes
  are published, as `/roster` shows an office the same apply created. The route reads only the current
  bodies of the kinds it charts, so a PMC's document is not read for it.
- **Never a seed.** Before the record is first read from the files it answers 503, with
  `Cache-Control: no-store`, and `client.orgchart` raises `UnavailableError`: a chart of the board alone
  would read as a Foundation with no officers. A read anybody may make does not seed the record nor take
  the lock its writes take; a signed-in read or the feed's catch-up (`feed.catch_up`) seeds it.

The roster draws it at `/orgchart` (`app/client/orgchart.py`, `orgchart.html`), public too, as BAT drew it at
`/roster/orgchart` before the roster moved out: each entry under
the one it reports to, by kind and then by name, with the board at the top. A `kind` or a `default` line is
drawn as a `resolution` line is. What cannot be placed under the board is in a section of its own, "Reporting line not
on record", each with its reason: `unknown` (a President's committee says there is no President), a
`reports_to` no entry has, or a line that leads back to itself; what reports to one is under it there.
Indenting stops at three levels, and an entry below that is listed beside its parent's reports, saying whom
it reports to. A body whose line leads into a loop without being on it is under the body it reports to;
the loop's first body, in chart order, heads it. Before the record is read the page answers 503 with an
empty state, as the API does. A reader who is not signed in gets `Cache-Control: public, max-age=300`, as
the API's; a signed-in reader's page names them in its sidebar, so it is `private`. The PMCs are linked to the
roster's home page for whoever it lists them to (`require_authorized`), and to projects.apache.org for everybody
else. Each body links to its page here, and each holder, named as a body's page names them, to the roster's page of
them. The names are kept for as long as the page may be (`orgchart.NAMES_FOR`): the page is anybody's, and a reading
of them asks the directory for every account. BAT's chart linked each office to its board history on
<www.apache.org>, which BAT core works out from the published minutes; the roster cannot read those, and its chart
has no such link (#49).

## The roster's changes

Every change the roster makes is saved through `store.save`, which compares each body as it was
with what it is now and logs what changed in `rosterchange` (`app/roster/change_feed.py`): a body
established, ended or renamed, who chairs or holds it now, who joined or left it as a member - of a
PMC, a committee, the board - or as a committer. It does not matter where the change came from: the
board records feed, the write API, reporter's import, or committee-info read back after an edit
made round the roster all arrive the same way.

That log is the roster's own feed, its ids the cursor, and it has two consumers: the directory service,
which keeps its place in its own database, and the roster's notices, whose place is `changecursor` (`app/roster/notices.py`), which mail a PMC's private
list of each committer added or removed - and, once `roster.board_notices` is on, board@ of each PMC
member added or dropped. Each row carries where the change came from, as the event log does, and the
vote a PMC member gave with a committer. The notification only says that it moved: on the `roster` topic once
`pubsub.publish_url` is set, and in-process until then. The first reading of the files logs nothing,
since it is where the roster starts rather than something that changed in it.

- A body the record tracks no committers for - `committers` absent, which is what the files read
  as - says nothing about committers: read as none, every one would be said to have left. A body
  renamed in the files by hand is read back onto the record it had, committers and all.
- A current body gone from the files without a rename is said to have ended.
- An `ended` row names the body a merge gave the works to in `detail`, as `merged_into` on the body does,
  so a reader can tell a merge from a termination without fetching it. It is empty where no target is
  known - a retirement to the Attic, a resolution that names none, or a target the roster does not hold -
  and for a PMC that became an office. A `renamed` row's `detail` is the id the body had.
- An import of reporter's history says nothing: what it fills in is the record catching up on the
  past, not a change to carry into LDAP.
- A seat on the board the feed fills or a director leaves, while the record has no board, is said all
  the same, so `cn=board` follows before committee-info.txt has its directors table.

Who joined and who left one body in a window of days is read from this log, under every id the body has
had (`client.membership_changes`, `app/roster/membership_log.py`). The log covers a PMC from the later of
the roster's first reading of the files and its first logged change, to the last reading of the files that
succeeded (`rosterreading`, one a day), where no two readings lie more than `READING_GAP` apart: an edit
made round the roster is logged when it is read, so a lapse puts a change in a later window than the one
it was made in. It covers committers not yet: the write API logs only the changes made through it, and a
committer added in LDAP round BAT never reaches the record. A window the log does not cover whole is
answered as not covered, never as a window in which nothing changed.

### History from older sources

What happened before the log began comes from older sources, and never enters the log: the log is
consumed, and a change in it is carried into LDAP and announced (apache/tooling-migration#37). It is kept
in `rosterhistory` instead - who joined or left which body's PMC or committers, on the day the source
gives, or between the reading before the change and the first that shows it - with its source
(`backfill:committee-info`, `backfill:reporter`) and what the source read (two svn revisions, or
reporter's date). `rosterhistorycoverage` says, per body, role and source, from when to when the source is
whole and which windows in that it could not read.

`client.membership_changes` answers both together. Each change says its source - the log's own `seed`,
`feed` or `api`, or a backfill's - and each role lists its sources under `coverage`, the log as `observed`.
A window is covered where the sources together cover every moment of it. `covered_from` and
`covered_until` are the run of sources, back to back, that ends last: a backfill that ends before the log
begins leaves a moment nobody covers, and `covered_from` stays where the log begins.

A row is kept under the body's id in the record when it is written: a backfill resolves the name its source
gives, and a rename the roster makes later moves the body's history with it, in the same transaction
(`service.save_roster`). So the history is read under the body's id alone, and an id another body takes later
starts with none. Where the log covers a role, a source is counted only up to where the log begins: from there
the log is the record, and a source reaching into it says nothing twice.

A backfill writes through `service.replace_history`, which replaces what that source held of a body's
role, in one transaction, so it can be run again. It refuses what could not be read back - a role or a change
it has no word for, a time with no timezone, a day that is not one, a stretch or a gap that ends before it
begins - and then writes nothing. The backfills themselves are
apache/tooling-migration#38 (committee-info.txt's history) and apache/tooling-migration#39 (reporter's).

`rosterevent` is a different thing: a sentence per change saying who made it and on what authority,
for a reader of the roster's history rather than for anything acting on it.

## Its database

Everything the roster keeps is in one SQLite file, `roster.db` in the state directory (`db.sqlite_db_file`): the
record (`rosterbody`, `rosterlayout`), its history (`rosterevent`), its changes (`rosterchange`) and the notices'
place in them (`changecursor`), its own place in the board records feed (`feedconsumption`), what it read back
(`rosterreadback`), when it read the files (`rosterreading`), history from older sources (`rosterhistory`,
`rosterhistorycoverage`), the banner an admin sets (`systembanner`, below), and its invitations. `app/roster/tables.py` holds the tables, on the one metadata of
`app/db`; `app/db/migrations` is the Alembic chain, run at startup and checked against the tables. Only the roster
reads and writes it: `app/roster/service.py` for the record and `app/roster/invitations.py` for the invitations.

The chain is BAT's own for the roster (apache/tooling-agenda, `app/roster/migrations`), revisions 0001 to 0007, so a
database BAT made is at head here. A deployment starts from a copy of the `roster.db` BAT made, as the directory's
started from BAT's `directory.db` (apache/tooling-migration#8). In BAT, revisions 0003 and 0005 copied the roster's
rows out of BAT core's database; here there is no BAT core's database to copy from, and a database made here is new,
so the two do nothing. Neither can be undone: the way down would drop the record and the roster's place in the feed.
To go back past the move, BAT takes its own copy of the roster again: stop this service, and start BAT with no
`roster.url`, on the `roster.db` it had or the one this service wrote, which BAT's chain reads as its own.

### Invitations

An invitation (`app/roster/invitations.py`) is somebody a PMC voted in who has no account yet. It
holds their name and address, which BAT core's database never holds. The routes are in
`app/roster/api/invitations.py`; only the PMC's members and the Secretary are answered - not an admin.
The invitation is mailed to the candidate from the member, under the name the directory has for them.
Where it has none, or cannot be asked, the name is the one committee-info writes them with, and
where that has none either, their uid. The private list is copied. Somebody with an account is added,
not invited, so where the directory cannot be asked whether anybody has the address, the draft and the
invitation answer 503 and nothing is sent. What happens next
arrives as the events in [people events](https://github.com/apache/tooling-agenda/blob/main/docs/people-events.md), which `invitations.on_event` takes once
something sends them.

## What the rest of BAT reads

The roster is to be the one reader of committee-info.txt, committee-info.yaml and the Incubator's
podlings.xml, with everything else asking it and getting documents rather than the files' own shapes.
These are what it answers so far:

| | What it answers | Where |
| --- | --- | --- |
| `bodies.listed()` | the bodies section 1 lists - what says a body exists today - and the name each is listed under | `app/roster/bodies.py` |
| `podlings.register()` | every podling, incubating, graduated and retired | `app/roster/podlings.py` |
| `podlings.renamed(...)` | `(the name then, the name now)` for every name a podling that renamed was filed under | `app/roster/podlings.py` |
| `bodies.renamed()` | every body that renamed: its id, the name it goes by now, and the names before it | `app/roster/bodies.py` |
| `names.of_register(...)` | the same for every podling that renamed | `app/roster/names.py` |

Of record, `bodies.listed()` is what the record would render into section 1. Until then it is section
1 of the working copy, read afresh through the roster's own reader each time - so a reader gets the
same answer either side of the flip, and an edit made to the file by svn is seen at once rather than
at the next seed. Section 1 alone: a director written without a uid, or a committee-info.yaml that
will not parse, is wrong somewhere else and does not stop the answer.

A podling is not in the record. podlings.xml is the Incubator's, and a podling is not a body the board
created, so the roster reads the file and keeps nothing of it: no document in the index, no change
event, nothing in the files it renders. `GET /api/roster/podlings` gives each one as
`{id, name, status, ended?, former?, description?, renamed?}`, where `former` is the ids the Incubator
filed it under before (`resourceAliases`), and `renamed`, on a podling that renamed, is `{name, former}`:
the name it goes by now and every other name and id it was filed under (below). Where the working copy
has no podlings.xml at all - an instance run without the Incubator's data - it answers the Incubator's
published copy instead (`podlings.served`), so that the graduation picker still has podlings to offer.
What reads this answer through `roster_client.podlings` reads the published copy too: BAT's podlings,
and the directory's daily drift check. The readers of the record do not fetch it: they ask with
`?fetch=false`, which answers 503 where the working copy has no register, rather than the published
copy. A reader that wants the working copy brought up to date first updates it itself
(`working_copy.Files.update_podlings`, BAT core's data source in BAT's process) before it asks.

A podling that renamed is one podling to everything that reads a name. podlings.xml says so in
`resourceAliases`, and in `<resolution link>` where that names one of the podling's own ids - Amber is
filed as `amber`, with `oltu` beside it, and its resolution links "Oltu". A link naming anything else
says where the podling went, not what it was called: "DB Derby" is a part of a project, "OpenZipkin" a
project outside the Foundation.

### What something was called

`app/roster/names.py` gives one shape, `Renamed`, to what a body or podling that renamed is called now
and what it went by before. A podling's names are what podlings.xml says above. A body's are the
record's `former`, every name it went by, oldest first; while the files are of record, they are read the
way the record is seeded from them, so committee-info.yaml's `:previous_name:` gives the one it has.
`GET /api/roster/names` gives them as `{bodies: [{id, name, former}], podlings: [{id, name, former}]}`,
the bodies by id. Either way a body's name now is the one section 1 lists, not the yaml's `:name:`,
which is not always the same ("Security" for "Security Team"), so the answer does not move at the flip.
It reads the register as it stands and changes no name lookup. It answers 503 where the register
cannot be read, and where the files cannot be seeded from - which includes a director's row written
without a uid, which `bodies.listed()` answers past, since it reads section 1 alone.

Name lookup is folded from that one shape, the documents `{id, name, former}`, and through two calls
alone (`aliases.fold_renamed_bodies`, `aliases.fold_renamed_podlings`). BAT core folds the bodies from
`GET /api/roster/bodies`' `renamed` when it loads its committees, and the podlings from each podling's
`renamed` in `GET /api/roster/podlings` when it loads its podlings - so the podlings fold whether or not
committee-info can be read. The readers of the record fold the register wherever the record is read:
a publish and a re-index from the same `renamed` in `GET /api/roster/podlings?fetch=false`, before they
read the minutes (`minutes_register.fold_register`), and each script that reads the published minutes from
the register `scripts/fetch-minutes-corpus.sh` puts beside them. The two are folded apart because they are read apart, and each replaces only the last
of its own kind. A podling's names are folded below aliases.yaml and a body's: a name either of those
reads keeps their reading.

What the roster load folds for a body is not quite what the endpoint answers. It folds each old name to
the name the yaml writes now (`:name:`), since name lookup resolves that name to the id, and a
different spelling could be a different id. Until the flip it reads the yaml alone, so an entry with a
`:previous_name:` and no `:name:` is in the answer and not in the fold. Once the record is of record it
folds the record's whole `former`, which the yaml rendered from the record would cut to the last.

aliases.yaml is not part of the answer. It is how BAT reads the record's own spellings - "VP of" for an
office, a heading misspelt one month - but some of its entries are renames committee-info.yaml records
too: Isis is Causeway in both. Those stay, because the reading CI compares cannot reach
committee-info.yaml, which is private, and without them the reading would split those bodies.

The minutes pages, the minutes re-index, the board records feed and the scripts that render and derive
the record read through these - the first three through `app/roster/client.py`, the minutes pages
asking which bodies exist through its `listed`, which reads section 1 alone (`GET /api/roster/listed`) -
and BAT's people roster through `GET /api/roster/bodies` (below). So
does `scripts/check-minutes-index.py`, for who each snapshot of committee-info.txt names as a body's
chair or holder (`bodies.holders_in`), read leniently: an old snapshot the record would refuse is still
read whole. The rest of BAT - the apply's committee changes, and the script that checks committee-info
against itself - still reads the files, and moves next.

### The alias table

aliases.yaml maps the names the record writes a body by to the body's id: "Brand Management" to `brand`,
both names of Responsible AI to `rai`, whose name slugifies to an id nobody types. A reader matches a name
the way `app.aliases` does: with "VP of" and "PMC:" taken off and the case folded (`_lookup_key`), neither of
which is in the table. The roster owns the bodies and their ids, so it owns the table (apache/tooling-migration#82): its
copy is the one people edit, and `GET /api/roster/aliases` (`app/roster/api/aliases.py`) answers it to
anybody, in the file's own shape and sections, for BAT and the directory to read in place of a copy of
their own. The answer is the file alone: what committee-info.yaml and podlings.xml fold in (above) is not
in it, and neither is a body's former id. It changes only when the roster is deployed with another file, so
a reader may keep it for an hour.

### What BAT core loads

BAT core loads its committees and offices from `GET /api/roster/bodies`, and the podlings the
graduation picker offers, with what each that renamed was called, from `GET /api/roster/podlings`, and
from nothing else of the roster's, through `app/roster/client.py`: in process for now, each call answering what the
route answers, so moving the roster out is asking the client over HTTP ("Its client over HTTP", below). `GET
/api/roster/bodies` answers every body section 1 lists today, in section 1's order - the record's
document of each, with the name it is listed under, and on a committee its mailing lists as the record
names them (`record.mail_lists`, keyed by the slug of the name it is listed under, as BAT core keys a
committee): `private_list`, `dev_list` and `list_subdomain`, each where there is one. The roster's notices
and invitations write to a private list by the same rule, keyed by the body's id. And, for as long as the
files carry them:

- `written`: the name and address each uid is written with. BAT names a person as the directory does,
  and as the files write them only where the directory has not named them.
- `title` on a body: the yaml's `:name`, the portfolio its chair holds as an officer - "Security" for
  the Security Team. `without_account` on a body whose chair or holder section 1 writes with an
  address that is not an account.
- `reporting`: section 2 as written, and the ids the yaml has an entry for, which report monthly where
  section 2 does not say. BAT reads it only while `roster.reporting_section` is on, and seeds its own
  schedule from it once.
- `renamed`: each body that renamed, under the name the yaml writes now, which is what name lookup
  folds to.

Of record, the answer is the record's. Until then it is the files', read afresh from the working copy, so
an svn edit is seen at the reload it triggers. Files the reader refuses answer 503, and BAT keeps the
roster it holds until they can be read again. Only BAT starting with nothing asks for the record as it
was last read (`?recorded=true`), which may be older than the files, and so is never answered unasked. A member written with an address that is not an account is no member the record holds,
and BAT does not list them.

## Seeded from the files

The first time it runs - the first feed notification, the hourly catch-up, or the first API read -
the roster is read out of committee-info.txt and .yaml in its working copy
(`app/roster/committee_info.py`). Every publication that exists at that moment is recorded as
skipped: BAT's apply writes the files before it publishes, so the files already carry it. The
changes are idempotent for the same reason. The log is read before the files, so a log that cannot be
read - the feed asked over HTTP and not answering - seeds nothing, rather than a roster that skipped
nothing and would apply every publication there has been at its next catch-up. What else the roster does
where the feed cannot be asked is in "Its client over HTTP" in docs/board-records-feed.md.

The roster asks for its files - committee-info.txt and .yaml, and podlings.xml - through
`app/roster/working_copy.py`, and imports nothing of BAT core for them (#1228). Whoever runs the roster says
where they are (`working_copy.use`). In BAT's process that is BAT's own working copy (`app/roster_files.py`):
one checkout of committee-info, one lock across a read and the commit that writes it back, and BAT's check
that refuses a commit as out of date. While the files are of record, BAT core's own apply takes the same lock
(`app/api/routes/secretary.py`, `_committee_info_for_update`), so the two never write past each other. A
roster that runs apart will be given a working copy of its own, which the deployment provides.

Anybody the files write keeps the name written there. Somebody new to the files - a member added, a new
chair - is written with the directory's public name (`rendering.named`), and the directory is asked only
when there is such a person. Somebody it names by their uid is written by their uid, as before. Secretary
records gives standing and no names, so it has nothing to add. A directory that cannot answer leaves the
names it gave last; where it never named somebody new, nothing is written (`UnnamedError`), since a uid
written for a name would stay in the files as the name they then write.

Reading splits each file into the **record** and the **layout** - the name and address written
beside each uid, remarks, table order, column widths, headers, and section 2 as written. The layout
is the renderer's and nobody else's. Names stay there until a records service publishes them; a
person the files have never written is named from the directory, by public name only.

The layout also carries, as written, what the files say and the record does not model:

- a section 3 block's columns, where another writer laid its rows out in columns of its own - names
  and addresses padded to the longest of each, say, with one space after. Such a block is written back
  in its own columns and widens them for a longer row; a new block is written BAT's way
  (`app.committee_info_file.sections.MemberColumns`);
- a section 3 heading in words of its own - "est. 12/2000, reestablished 10/2002" - while the record's
  establishment is what it was. A heading that is a plain date, "est. 5/2019" as well as "est. 05/2019", is
  read into the record and written back as it was; where the record holds another month - the yaml's - it is
  a gap;
- `:diary` in the yaml (`layout.CARRIED_KEYS`), and a yaml `:name` other than the one section 1 lists,
  until the record renames the body.

None of these is a gap, except a plain-date heading the record contradicts. `:mail` is record data (1.3):
read from the yaml, and rendered back from the record.

## Rendering, and the flip

Rendering puts record and layout back together. An unchanged record renders the files it came from
byte for byte, and a changed one renders the change the way BAT's apply writes it - a new PMC in
name order, a renamed one re-sorted in the tables.
`tests/roster/test_roster_committee_info.py` holds each change to what the apply writes for the same
resolution.

The yaml is the one place the two differ on purpose: `CommitteeInfoYamlSerializer` dumps with sorted
keys, so the apply reorders the whole file on every write. The renderer keeps the file's order.

**Phase 1, now: the files are of record.** They are where a PMC's roster and a body's details change -
by hand, by Whimsy, by BAT's own apply - so the roster follows them rather than the other way round:

- Once a day (`app/tasks.py`) it is read again from the working copy, keeping what only the record
  holds: committers, which the files have never carried, and memberships that ended on a day, which
  the files forget the moment they end.
- The write API changes committers only. A PMC's members and a body's details answer 409 - a change
  made only to the record would be gone at the next re-read.
- The same daily task round-trips today's files: reads them into the record and renders them back.
  `/admin/server-status` shows any file that does not come back byte for byte, and every fact
  `committee_info.gaps` finds the files state and the record does not hold. It shows the first 40
  lines of each file's diff; "Show the full diff" opens the whole of it, as that check computed it,
  from `/admin/roster-drift/<file>/diff`, which answers 409 when a newer check has replaced the one
  the page shows. Above them, one line says whether the record holds every
  member, chair and officer the files name (`committee_info.missing_people`). Byte for byte alone is
  not enough: rendering an unchanged record writes what the layout remembers, so a record that lost a
  chair renders the file it came from all the same, and only the gaps see it. What the record writes
  that a yaml entry does not say yet - the `:established` of a committee whose section 3 block is headed
  with the month - is a line of its own with its value, "will add :established 2009-11 for ...", and
  not a file that fails to come back (`rendering.additions`). Every key the record adds is listed so.
  Nothing commits those lines before the flip: BAT's apply writes the yaml from the yaml it parsed, not
  from the record. They land with the roster's first commit once it is of record, the hourly catch-up's
  at the latest (`feed.catch_up`).
- Over history, `scripts/check-roster-round-trip.py` does the same against every snapshot
  `scripts/fetch-committee-info-history.py` fetched, and fails on any round trip or gap. The history
  is of committee-info.txt only, and the file is private, so it runs where the history is and never
  in CI.

**Phase 2: `roster.of_record: true`.** The roster is the one writer of committee-info in BAT. BAT's
own roster loads its committees from the record, rendered into the models it reads today. The
post-meeting apply stops committing the two files: what the resolutions change reaches the roster
through the feed, and the roster commits it. It reads neither file, as text or otherwise: what it asks
before carrying a resolution out - whether the committee, office or PMC roster it acts on is there, who
on a PMC is the chair a resolution names without an account - is asked of the record as the roster
renders it into the two files' models, read back at head first, with each resolution it carries out
laid over the record for the next to be asked of (`app/roster/trial.py`). The apply asks it through
`roster_client.trial`, which has no route yet (it becomes `POST /api/roster/trial`): the roster answers
the models (`CommitteeInfo`, `CommitteeInfoYaml`) as JSON, not the files' text, which does not always
read back as it was rendered - a name with two spaces in it, or one that starts with a digit. Each
resolution is a new ask, with every one taken before it laid again over the record as it is then, so
the answer is one record with all of them on it. What the roster would refuse of a resolution parks
it before anything is mailed. The write API changes PMC members and details too.

Whimsy and a person with svn may still change the files, and the aim is that they do so less as the
roster offers the same changes itself. So the roster does not overwrite them:

- Every write takes the working copy to head first (`files.for_update`). Where the record no longer
  renders what is there, somebody changed the files round the roster, and they are read back in -
  keeping what only the record holds, as the daily re-read does, and logged in `rosterevent` as read
  from the files. The revisions are pinned until the write's commit, so one landing in between is
  refused rather than reverted.
- An svn commit to either file that BAT hears is read back the same way before BAT reloads its
  committees (`app/watched_changes.py`, which `app.webapp` registers the read-back with through
  `on_commit`), and so are startup, a pubsub reconnection
  (`DataBundle.initial_load`) and the daily re-read. Files the reader refuses stop none of those:
  BAT loads the committees as the record has them, and a write answers 409 until the file is fixed.
- The commit comes before the save, and both files go in one revision. A write whose commit fails
  changes nothing and answers 503; a publication whose commit fails is recorded as failed and
  applied again at the next catch-up. A change saved without its commit would be taken back by the
  next read-back. A save that fails after its commit landed answers 500 and says so: the file has
  the change, and it is read back at the next write, without the day or who made it.

Reading back keeps the record's day where the file says only the month, every rename with its day
where the file names one previous name and no day, and an ended body whole - the files stop listing
it, or keep a yaml remnant that reads as a current committee with nobody on it. A body ended and
then listed again by hand stays ended: a body comes back through the board's feed.

A resolution the record would carry without its action is one the roster cannot write, so the apply
parks it for the Secretary before writing or mailing anything, and the checklist keeps it parked:
the file is then changed by hand, and read back like any other edit.

**Before turning it on.** Section 2 has to have left the file (see below). The round trip and its
gaps have to hold over the file's history and day after day. Since 1.5 the feed carries an office
being created and ended. An instance that ran of record on a build that saved before committing
may hold a change it saved and never committed, which the first read-back takes back: commit what
the record renders before upgrading such an instance.

## Section 2 is BAT's

committee-info.txt's section 2 - which quarter each project reports in, and who is asked to report
at the next meeting - is about the board's agendas, not about who a body is, so the record does not
carry it. The roster keeps it in the layout as written, only to render the file back while the file
has it.

`roster.reporting_section` says whether it does. While it is on, BAT reads the schedule from the file
and the apply writes the next-month list there, as it always has. Turned off, the file is written
without section 2 (section 3 keeps its number), and the schedule is BAT's own
(`app/actions/reporting_schedule.py`, tables `reportingschedule` and `reportingnextmonth`): seeded
once from the section the file last had, by the ids the roster gives its names; moved by the apply -
a new project to the quietest quarter, an ended one out, a renamed one under its new id; and moved by
the Secretary or an admin with `PUT /api/committees/<id>/reporting-months` `{months}`, a quarter or
all twelve, which answers 409 while the file still carries the section.

Turning it off is announced to the file's other readers first: whatever reads section 2 stops
finding it. `roster.of_record` refuses to start with it on.

An instance whose roster was already of record before migration 0031 is the exception: it never
re-reads the files, and 0031 carried section 2 over as the layout stored it, not as the roster had
rendered it with the bodies' own months. Before turning the switch off there, read the files back
once: start with `roster.of_record` off, `POST /admin/roster/reseed` (which refuses while of
record), and turn it on again. The files were rendered from the record, so they carry what it did;
otherwise BAT's schedule is seeded without the quarter moves and the projects established since the
files were last read.
Until the apply next commits the file, it still carries the section it had, which BAT neither reads
nor updates from then on. Seeding needs that section: with the switch off and no schedule yet, a file
without section 2 seeds nothing and logs an error, and every committee reports monthly until it is
seeded.

The secretary's checklist follows the switch: while it is on the line reads "Update the reporting
section within committee-info.txt" and links the file; off, it reads "Work out who reports at the
next meeting" and names no file (`reportingSectionInFile` on the post-meeting actions).

## reporter's history

`POST /admin/roster/import-reporter` imports reporter.apache.org's `data/history/projects.json` and
`pmcs.json` once, as the roster's own history (`app/roster/reporter.py`). It fills in and never
overwrites: committers for a body that tracks none yet, a joining date where the record has none.
Who is on a PMC stays committee-info.txt's answer; a PMC member reporter has and the file does not is
counted, not added. The epoch is read in UTC, and `0` becomes `before-tracking`.

## The reporting lines of the offices that were there first

The roster applies each publication once, from when it was seeded, and records every publication that
existed then as skipped - so an office older than the seed has no line from the feed (see "Whom an office
reports to", above), even where an adopted resolution states one. `/admin/roster/reporting-lines` shows,
office by office, what the import would do now, and its form posts
`POST /admin/roster/import-reporting-lines`, which does it (`app/roster/line_import.py`). Both are admins'
alone, behind the `ADMIN` blueprint's guard.

- **The newest adopted decision filed under the office that sets a line**, from every decision recorded,
  authored or derived (`board_record_client.decisions_since`). Adopted is `approved`: the store holds no
  line on any other. Within one meeting the later decision has the last word.
- **What the Secretary applied is the record.** Where a meeting has an authored decision on the office,
  its derived decisions on it are not read: the minutes read back a month later fill in only what the
  authored row lacks - an authored row applied before BAT read lines has the derived row's
  (`board_records.lines_read_back`).
- **Only the newest line.** Where the record cannot keep it, the office stays blank, and the table says
  why: an older line is one the board replaced, and never taken in its place.
- **Set by the record's own rules** (`changes.set_line`), the meeting's day as `reports_to_since`: never
  to anything but the board or a current office, nor to the office itself, nor round a loop, nor from a
  meeting before the office was created. Nor from a meeting before the newest adopted decision that
  created or ended the office, which the import reads from the decisions themselves, since an office the
  record holds with no `office_since` nor `established` cannot say when it began: the line was its
  predecessor's. The lines are set in the order of their meetings, so of two that would close a loop the
  older one is kept.
- **It fills in and never overwrites.** An office with a line keeps it, an ended office is not filled,
  and a second run changes nothing. Each line set is logged in `rosterevent` with the source `import` and
  the admin who ran it; nothing goes on the roster's own feed.
- **What it answers** is the page again, with the table of what it did: each office, the line found and
  the meeting that set it, or why it set none - no adopted decision, a line not kept, a line it has
  already, an office that has ended - and each id a decision names that the roster holds no office for.

## How it runs

`app.webapp` makes the app, which runs the roster and nothing else, in a process of its own beside BAT core:

```sh
hypercorn 'app.webapp:create_app()'
```

Its configuration (`app/config.py`, `config.yaml.example`) says where the services it asks answer - `agenda.url`
(BAT core, whose JWTs it checks against the keys there), `directory.url` (whose accounts and admin groups its roles
read) and `board_records.url` (the feed it applies, which BAT core serves) - and `roster.working_copy`, where its
files are. BAT, for its part, sets `roster.url` to where this process answers, and then runs no roster of its own:
its client asks there, and its admin pages for the roster ask the roster's routes there
(apache/tooling-agenda, `app/admin/roster_operations.py`).

A configuration BAT's `app/roster_app.py` ran on (`serves: roster`) loads here with these changes: no `serves`; no
`roster.db_file`, which `db.sqlite_db_file` replaces, and which the `roster` section refuses, as it refuses any key it
does not have; and `agenda.public_url` where the [NOTICE]'s link to BAT's page of the body took `base.public_url`, which
`roster.board_notices` requires. A `roster.db` the scaffold of this repository made, at its empty revision `0001`, does
not start: the revision has BAT's id, so the chain takes the invitations as made. Delete it, and the app makes a new
one.

What it starts (`app.webapp`, `app.tasks`): the roster's routes on the `API` blueprint, its database, the keys it
signs with and publishes (`svc:roster` alone), the hourly catch-up on the board records feed and the notices, the
daily reading of the files, and the pubsub topics of the board records, of its own changes for the notices, and of
svn's commits to its files.

Its files are a working copy of its own (`app/roster_working_copy.py`), laid out as BAT's data directory:
`committers/board/committee-info.txt` and `.yaml`, and `incubator/podlings.xml`, each checked out by the
deployment. committee-info is read and written back as BAT's is, by the same class (`app/committee_info_copy.py`).
A commit to it, or to podlings.xml, heard on svn's topic takes the copy to it, and the roster reads back an edit made
round it. At its start every file is taken to head and read back first. It commits as `svn.user` with `svn.passwd`;
an update uses the svn credentials of the user it runs as. Without `roster.working_copy` it has no files
(`roster_working_copy.Nowhere`): whatever reads them answers as for files it cannot read, nothing is committed, and
it hears no commits.

The roles its routes check are its own (`app/roster/roles.py`): ADMIN a member of `cn=infrastructure-root` or
`cn=tooling`, as the directory answers them; SECRETARY the holder of the Secretary's or the Assistant Secretary's
office among the roster's own current bodies; and anybody with an account the directory knows is known. It reads
them at its start, every hour, after each change to the roster or committee-info it hears of, and every minute while
the directory did not answer for a part, or the accounts or the admins have never been read
(`app.tasks.read_stale_roles_again`) - not for a refusal once they have, which only the deployment puts right. A part
it cannot read keeps what it read last, and a directory that refuses the roster's JWT is logged as an error. Until the
accounts and the admins have been read once, a check of who the reader is answers 503 and says so - a page that needs
a role is the house 503, and one that needs none is drawn without roles - and not the 403 of somebody who may not. The directory lets the roster ask for the two admin groups, and
refuses it any other (apache/tooling-directory#75). The test login grants roles to its own session while
`ROSTER_E2E` is set, which no deployed instance sets (`app.access`).

Some settings are read in both processes and must say the same in each: `roster.of_record` (BAT asks the roster's
trial only where its own says of record), `roster.reporting_section` and `roster.board_notices`. A [NOTICE] links to
BAT's page of the committee, at `agenda.public_url`. With `pubsub.publish_url` unset, BAT core and the directory
learn of the roster's changes only at their hourly catch-up. BAT and the roster each hear a commit to committee-info
on their own, so BAT may load its committees from the roster before the roster has read the commit back; BAT then
has them at its next reload of the roster.

## Read-only

For the steps of the migration that move a write from one place to another - the flip of `roster.of_record`, and the
copy of its database (apache/tooling-migration#8) - the roster can be made read-only without a deployment, in either
of two ways (`app/read_only.py`, taken from the directory's, apache/tooling-directory#89):

- An admin sets it on `/admin/banner`, Banner and read-only among the admin pages, with a reason, which the roster
  keeps in its database (`systembanner`). Earlier messages can be used again. The same page sets a banner that is
  only a notice. Saving it read-only waits until the writes under way are done - each holds its lock to its end: the
  record's (`store.LOCK`), the notices' and the invitations' - so that the switch cuts none off half way.
- An operator creates the file `read-only` in the state directory; its text is the reason. This works where the page
  cannot be reached, or while the database itself is copied. The file wins, and while it is there the roster does
  not read the banner from its database at all, so a database that cannot be read then changes nothing. While the
  file is there the banner cannot be changed (409): a row written then could land in the copy that is left behind.

To copy the database: create the file, wait until the server status page (or the banner page) says no write is
under way, then copy. A file cannot wait for a lock the way the page does, so a write that began before it finishes
first. Do not deploy or restart the roster while the file is there: at its start the roster makes and migrates its
database, which is a write the switch does not stop.

While either is set, every page says so and why, and the server status page says by which. A request that would
change something - any method but GET, HEAD and OPTIONS - is refused with 503 and the reason, but for the switch
itself (`POST /admin/banner`), the draft of an invitation (`POST /api/roster/record/<id>/invitations/draft`), which
keeps nothing, and BAT's request for a reading (`POST /api/roster/refresh`). That one reads nothing while read-only,
since a reading writes the record: it answers `null` as after a reading that could not be done, the last reading stays,
and `RoleChanges.covered_until` tells BAT which reading an answer reaches.

What the roster does without a request is held: the catch-up on the board records feed (hourly, and on its topic),
the notices' catch-up on the roster's changes (hourly, on its topic, and after the roster's own change), the reading
back of committee-info after a commit heard and at the start, and the daily reading of the files. Each
catch-up waits at its place. svn's working copy is still taken to each commit, and the roles are still read.

Under every gate, saving the record (`store.save`, `store.log_changes`), recording what the roster made of a
publication (`service.record_feed_consumption`), looking again for the board's decisions (`readback.check_again`),
committing committee-info (`files.commit`), and sending or moving an invitation raise `ReadOnlyError`. The switch
is asked once for a change of the record, before its commit: a commit that has landed is saved in the record
whatever the switch says by then, so that svn never says what the record does not. A catch-up the switch meets half
way stops there: the publication it stopped at is not recorded, not even as failed, no commit is begun, and the log
says it is read-only rather than that it failed. A publication whose commit landed just before the switch is saved
and, unrecorded, applied again after it, which changes nothing. A notice sent before the switch keeps its place; the
next waits. A request let through that would write all the same - the first read of a record never seeded, which
seeds it - and a write of the API the switch stops before its commit answer 503 with the reason.

Made writable on the page, the roster runs the two catch-ups and the reading back at once; with the file removed, at
the next hour, announcement or commit.

## What it does not do yet

- **The status of its feed and its changes.** What the roster made of each publication and its newest changes are
  `GET /api/roster/status`, which BAT's server status page shows; the roster's own shows its working copy and its
  roles. What an admin does to the roster by hand is on its own page, Roster operations (`/admin/roster`,
  `app/admin/roster_operations.py`): when committee-info was last round-tripped and the whole diff of each file that
  did not come back (`/admin/roster-drift?file=`, 409 where a newer check replaced the one the page showed),
  reading the files again, looking again for the decisions behind committee-info's edits, reporter's history, and the
  reporting lines with their import (`/admin/roster/reporting-lines`). Each but looking again runs what its route of
  the API runs (`app/roster/api/operations.py`, for an admin and for BAT core); looking again is the page's alone. The
  page it answers says what it did, or why it did nothing. The data browser here
  shows the roster's tables without the columns that name people (`app/admin/routes.py`). The banner on every page,
  and the read-only switch, are on Banner and read-only (`/admin/banner`, `app/admin/banner_page.py`; see Read-only).
- **A behaviour record with files.** The record (`tests/behaviour`) runs the app with no working copy, so each
  route that reads the files is recorded answering 503. Giving it the fixture's working copy is a change of the
  harness, in a change of its own.
