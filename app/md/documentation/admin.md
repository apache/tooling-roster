Admins (the Tooling PMC, and infra root) look after the instance. They do not read the roster.

## Data browser

*Data browser*, in the sidebar under *Administration*, lists the tables an admin
may browse, and only the columns listed for each. It has no tables yet.

## Server status

*Server status*, below it in the sidebar, says which database the instance runs
on, which migration it is at, whether outgoing mail is configured, and how many
people hold the Secretary role.

## Banner and read-only

*Banner and read-only*, in the sidebar, sets a banner shown at the top of every
page. Tick *Make the roster read-only* to refuse every change while you work on
the roster: the banner then gives the reason, and so does each refused change.
Reading goes on. *Clear the banner* makes the roster writable again, and it
catches up at once on what waited. An operator can make the roster read-only
without the page, with the file `read-only` in the state directory; while it is
there, the banner cannot be changed.
