// One person as the roster's page of them reads it: what the roster records them as being on now
// (`GET /api/roster/people/<uid>`). The roster answers uids and ids; the name the page says them by is the
// server's (person.html). BAT's (apache/tooling-agenda), less what it asked BAT's directory routes for.

import { jsonRequest } from '@/js/http';

/** One body the person is on: by id, with the name the record has for it. */
export interface Seat {
  id: string;
  name: string;
  kind: string;
}

export interface Sitting extends Seat {
  /** a day, `YYYY-MM-DD`, or `before-tracking`; null where the roster has never known it */
  joined: string | null;
  chair: boolean;
}

interface Committing extends Seat {
  joined: string | null;
}

/** What the roster records `uid` as being on now. */
export interface Memberships {
  uid: string;
  /** null for somebody who does not sit on the board */
  director: { joined: string | null } | null;
  offices: Seat[];
  pmcs: Sitting[];
  /** the board's and the President's committees, and an office's advisory committee */
  committees: Sitting[];
  committers: Committing[];
}

const person = (uid: string) => encodeURIComponent(uid);

/** The requests the page makes, so it can be driven without a server. */
export interface PersonApi {
  memberships(uid: string): Promise<Response>;
}

export const personApi: PersonApi = {
  memberships: (uid) => fetch(`/api/roster/people/${person(uid)}`, jsonRequest('GET'))
};

/** Whether the roster records the person on nothing at all now. */
export function onNothing(m: Memberships): boolean {
  return m.director === null && m.offices.length + m.pmcs.length + m.committees.length + m.committers.length === 0;
}

/** `a PMC`, `3 PMCs`: one said as a word, since "1 PMC" is a count where a sentence wants an article. */
function some(count: number, one: string, many: string): string {
  return count === 1 ? one : `${count} ${many}`;
}

function andJoined(parts: string[]): string {
  return parts.length < 2 ? (parts[0] ?? '') : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`;
}

/** What they are on of the PMCs, and what they chair of them: "is on 3 PMCs", "chairs 1 of them". */
function onPmcs(pmcs: Sitting[]): string[] {
  if (pmcs.length === 0) {
    return [];
  }
  const chairs = pmcs.filter((p) => p.chair).length;
  const on = `is on ${some(pmcs.length, 'a PMC', 'PMCs')}`;
  if (chairs === 0) {
    return [on];
  }
  if (pmcs.length === 1) {
    return [on, 'chairs it'];
  }
  if (chairs < pmcs.length) {
    return [on, `chairs ${chairs} of them`];
  }
  return [on, chairs === 2 ? 'chairs both' : `chairs all ${chairs}`];
}

/** What they do on the other committees. A chair need not be among a committee's members - section 3
 * may not list them - so chairing every one is said as that alone: "chairs a committee", not "sits on". */
function onCommittees(committees: Sitting[]): string[] {
  if (committees.length === 0) {
    return [];
  }
  const chairs = committees.filter((c) => c.chair).length;
  if (chairs === committees.length) {
    return [`chairs ${some(chairs, 'a committee', 'committees')}`];
  }
  const on = `sits on ${some(committees.length, 'a committee', 'committees')}`;
  return chairs === 0 ? [on] : [on, `chairs ${chairs} of them`];
}

/**
 * The record said in one sentence, the person by name: "Jessica Orn is a director, holds an office, is on
 * 2 PMCs, chairs 1 of them and commits to a project." Undefined where the roster records them on nothing,
 * which the page says in its own words.
 */
export function summary(m: Memberships, name: string): string | undefined {
  const parts = [
    ...(m.director !== null ? ['is a director'] : []),
    ...(m.offices.length > 0 ? [`holds ${some(m.offices.length, 'an office', 'offices')}`] : []),
    ...onPmcs(m.pmcs),
    ...onCommittees(m.committees),
    ...(m.committers.length > 0 ? [`commits to ${some(m.committers.length, 'a project', 'projects')}`] : [])
  ];
  return parts.length === 0 ? undefined : `${name} ${andJoined(parts)}.`;
}

/** A day the roster knows, or undefined for `before-tracking` and for none: the page shows a dash. */
export function since(joined: string | null): string | undefined {
  return joined !== null && /^\d/.test(joined) ? joined : undefined;
}

/** Whether a committee row is an office's advisory committee rather than a committee of its own. */
export function isAdvisory(seat: Seat): boolean {
  return seat.kind.endsWith('office');
}
