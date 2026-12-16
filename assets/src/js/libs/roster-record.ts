// The roster's own record of one body, as its pages read and change it: who is on the PMC and who is
// a committer, by uid, with the day each joined - and what the reader may change of it, which the
// roster answers as each write would (`GET /api/roster/record/<id>/may`). The write still decides;
// this is only what a page offers.

import { jsonRequest } from '@/js/http';
import { VACANT } from '@/js/libs/accounts';
import { accountsSearchUrl } from '@/js/libs/accounts';

export type MemberList = 'pmc' | 'committers';

export interface Membership {
  uid: string;
  /** a day, `YYYY-MM-DD`, or a month; absent where the roster has never known it */
  joined?: string;
  left?: string;
}

export interface RosterBody {
  id: string;
  kind: string;
  name: string;
  current?: boolean;
  chair?: string;
  holder?: string;
  description?: string;
  site?: string;
  pmc?: Membership[];
  /** absent where the roster does not track a body's committers yet */
  committers?: Membership[];
}

export interface RosterMay {
  uid: string;
  of_record: boolean;
  /** `remove`, as the PMC's: `any` for the Secretary, an admin or the chair, `self` for a committer */
  committers: { add: boolean; remove: 'any' | 'self' | null };
  /** whether the reader may see and make the PMC's invitations: anybody on it, and the Secretary */
  invite: boolean;
  pmc: { add: boolean; remove: 'any' | 'self' | null };
  details: boolean;
  resign: boolean;
  appoint_chair: boolean;
  /** the chair or holder whose resignation the reader may record from their letter: the Secretary or an
   * admin, of somebody else */
  record_resignation: string | null;
  /** the body's private list, where the votes the forms ask a link to are held; null where none is known */
  private_list: string | null;
}

/**
 * The list's archive on lists.apache.org, narrowed to the last 30 days and to subjects with VOTE in them:
 * where a PMC's [VOTE] and [RESULT][VOTE] threads are found. PonyMail reads `list?<list>:<date>:<query>`.
 */
export function voteArchiveUrl(list: string): string {
  return `https://lists.apache.org/list?${list}:lte=30d:&header_subject=VOTE`;
}

export interface Named {
  uid: string;
  name: string;
  /** `Member`, `Emeritus` or `Deceased`, as a person block says it; null for anybody else */
  standing?: string | null;
}

const path = (id: string) => `/api/roster/record/${encodeURIComponent(id)}`;

/** The requests a roster page makes, so a component can be driven without a server. */
export interface RosterApi {
  body(id: string): Promise<Response>;
  may(id: string): Promise<Response>;
  named(uids: string[]): Promise<Response>;
  /** `vote`, for a committer: a link to the PMC's vote, left out where none was given */
  add(id: string, list: MemberList, uid: string, joined: string, vote?: string): Promise<Response>;
  /** `pmcToo`, for a committer leaving: off the PMC as well, in the same write */
  remove(id: string, list: MemberList, uid: string, left: string, pmcToo?: boolean): Promise<Response>;
  fetchUsers(term: string): Promise<Response>;
}

export const rosterApi: RosterApi = {
  body: (id) => fetch(path(id), jsonRequest('GET')),
  may: (id) => fetch(`${path(id)}/may`, jsonRequest('GET')),
  named: (uids) =>
    fetch(`/api/roster/named?${new URLSearchParams(uids.map((uid) => ['uid', uid]))}`, jsonRequest('GET')),
  // a day left empty is sent as none, and the roster takes today - '' is no day to it, and refused. The
  // roster's own form never sends one: RosterMembers asks for the day instead
  add: (id, list, uid, joined, vote) =>
    fetch(
      `${path(id)}/${list}`,
      jsonRequest('POST', { uid, joined: joined === '' ? undefined : joined, vote: vote?.trim() || undefined })
    ),
  remove: (id, list, uid, left, pmcToo) => {
    const query = new URLSearchParams([
      ...(left === '' ? [] : [['left', left]]),
      ...(pmcToo === true ? [['also', 'pmc']] : [])
    ]).toString();
    return fetch(
      `${path(id)}/${list}/${encodeURIComponent(uid)}${query === '' ? '' : `?${query}`}`,
      jsonRequest('DELETE')
    );
  },
  fetchUsers: (term) => fetch(accountsSearchUrl('/api/roster/accounts', term), jsonRequest('GET'))
};

/** Who is on the list now, by uid - or null where the roster does not track a body's committers. The
 * record leaves out an office's advisory committee while nobody is on it. */
export function currentMembers(body: RosterBody, list: MemberList): Membership[] | null {
  const memberships = list === 'pmc' ? (body.pmc ?? []) : body.committers;
  if (memberships === undefined) {
    return null;
  }
  return memberships.filter((m) => m.left === undefined).sort((a, b) => a.uid.localeCompare(b.uid));
}

/** What a body calls its `pmc` list: a PMC's is its PMC, an office's its advisory committee, and a board
 * or President's committee's is the committee itself. */
export type Circle = 'PMC' | 'advisory committee' | 'committee';

/** What a body's page marks its `pmc` list as (`data-committee` in body.html): a PMC's, an office's advisory
 * committee, or a board or President's committee's own members; anything else, a PMC's, as BAT's committee page
 * took it. */
export function circleOn(marked: string | undefined): Circle {
  return marked === 'committee' || marked === 'advisory committee' ? marked : 'PMC';
}

/** Who a card lists: who is on the list now, and on a board or President's committee its chair too.
 * The roster reads that chair from section 1 of committee-info.txt, and section 3 need not list them
 * among the members; the page named them before the roster was of record, and goes on naming them. */
export function listedMembers(body: RosterBody, list: MemberList, circle: Circle): Membership[] | null {
  const members = currentMembers(body, list);
  const chair = body.chair;
  if (members === null || list !== 'pmc' || circle !== 'committee' || chair === undefined || chair === VACANT) {
    return members;
  }
  return members.some((m) => m.uid === chair) ? members : [{ uid: chair }, ...members];
}

/** Whether the reader may take `uid` off the list: anybody, for whoever may remove; only themselves,
 * for a member the roster lets go but not take others off. Never the PMC's chair off the PMC, whom the
 * roster keeps on it until they resign the chair; a chair may leave the committers. */
export function mayRemove(may: RosterMay, list: MemberList, uid: string, chair?: string): boolean {
  if (list === 'pmc' && uid === chair) {
    return false;
  }
  const remove = may[list].remove;
  return remove === 'any' || (remove === 'self' && uid === may.uid);
}

/** Why the reader, leaving the committers, may not leave the PMC in the same write - or undefined where
 * they may. Before the roster is of record the PMC is changed in committee-info.txt, and the chair
 * resigns the chair before leaving it. */
export function pmcTooRefused(may: RosterMay, chair: string | undefined, bodyName: string): string | undefined {
  if (!may.of_record) {
    return 'The PMC itself is changed in committee-info.txt until the roster is of record.';
  }
  if (may.uid === chair) {
    return `You chair the PMC of ${bodyName}: resign the chair first, then leave the PMC.`;
  }
  return mayRemove(may, 'pmc', may.uid, chair)
    ? undefined
    : `The roster does not let you leave the PMC of ${bodyName}.`;
}

/** A day the server takes: today, as the roster counts it, in UTC - a later one is refused. */
export function today(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

/** What the server said went wrong, without the status line it prefixes to it (`409 Conflict: ...`). */
export async function refusal(response: Response): Promise<string> {
  const text = (await response.text()).trim();
  return text.replace(/^\d{3} [^:]+: /, '') || `${response.status} ${response.statusText}`.trim();
}

/** One change to a body, as the roster's history says it (`GET /api/roster/record/<id>/events`). */
export interface RosterEvent {
  at: string;
  /** `feed`: a board decision, published for `meeting`; `api`: made through BAT, `by` somebody;
   * `seed`: read from committee-info - the first reading, or an edit made round the roster; `import`. */
  source: string;
  by: string | null;
  meeting: string | null;
  summary: string;
  /** a link to the PMC's vote, given with a committer added */
  vote: string | null;
}

/** The requests a body's history makes. */
export interface HistoryApi {
  events(id: string): Promise<Response>;
  named(uids: string[]): Promise<Response>;
}

export const historyApi: HistoryApi = {
  events: (id) => fetch(`${path(id)}/events`, jsonRequest('GET')),
  named: rosterApi.named
};

/** Said on the window when a page changed a body's roster, for the rest of the page to read it again. */
export const ROSTER_CHANGED = 'bat:roster-changed';

export function rosterChanged(id: string) {
  window.dispatchEvent(new CustomEvent(ROSTER_CHANGED, { detail: id }));
}

/** What a body's details are, as the roster keeps them and the Secretary changes them. */
export interface Details {
  description?: string;
  site?: string;
}

/** The requests made about who holds a body and what it says of itself - all of them the roster's to
 * take only once it is of record. */
export interface HoldingApi {
  body(id: string): Promise<Response>;
  may(id: string): Promise<Response>;
  /** `uid` left out for the reader themselves */
  resign(id: string, left: string, uid?: string): Promise<Response>;
  appointChair(id: string, uid: string): Promise<Response>;
  details(id: string, details: Details): Promise<Response>;
  fetchUsers(term: string): Promise<Response>;
  named(uids: string[]): Promise<Response>;
}

export const holdingApi: HoldingApi = {
  body: rosterApi.body,
  may: rosterApi.may,
  resign: (id, left, uid) =>
    fetch(`${path(id)}/resign`, jsonRequest('POST', { uid, left: left === '' ? undefined : left })),
  appointChair: (id, uid) => fetch(`${path(id)}/chair`, jsonRequest('PUT', { uid })),
  details: (id, details) => fetch(path(id), jsonRequest('PATCH', details)),
  fetchUsers: rosterApi.fetchUsers,
  named: rosterApi.named
};

/** What the reader gives up by resigning from a body of this kind. */
export function resignation(kind: string, name: string): string {
  if (kind === 'board') {
    return 'Resign from the board';
  }
  if (kind.endsWith('office')) {
    return `Resign as ${name}`;
  }
  return `Resign as chair of ${name}`;
}

/** An answer a page can do without - the names beside uids, what the reader may change - or undefined
 * where there is none to be had, refused or never reached. The page draws what it has without it. */
export async function optional<T>(asking: () => Promise<Response>): Promise<T | undefined> {
  try {
    const response = await asking();
    return response.ok ? ((await response.json()) as T) : undefined;
  } catch {
    return undefined;
  }
}

/** Calls `then` whenever the page changes the body `id`, and answers what stops listening - for an
 * `$effect` to return. */
export function onRosterChanged(id: string, then: () => void): () => void {
  const changed = (event: Event) => {
    if ((event as CustomEvent<string>).detail === id) {
      then();
    }
  };
  window.addEventListener(ROSTER_CHANGED, changed);
  return () => window.removeEventListener(ROSTER_CHANGED, changed);
}
