import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  isAdvisory,
  onNothing,
  personApi,
  since,
  summary,
  type Memberships,
  type Sitting
} from '@/js/libs/roster-person';

// The sentence the roster's page of a person opens with. What the roster records is the server's
// (tests/roster/test_roster_people.py); what is asked here is that the sentence says it, and says it in English.

const nothing: Memberships = { uid: 'jdoe', director: null, offices: [], pmcs: [], committees: [], committers: [] };

const pmc = (id: string, chair = false): Sitting => ({ id, name: id, kind: 'pmc', joined: '2024-01-02', chair });

describe('the sentence a person page opens with', () => {
  it('names each kind of seat once, joined as a list', () => {
    const m: Memberships = {
      ...nothing,
      director: { joined: null },
      offices: [{ id: 'president', name: 'President', kind: 'executive-office' }],
      pmcs: [pmc('arbustum', true), pmc('boyau')],
      committees: [{ id: 'concom', name: 'Conferences', kind: 'presidents-committee', joined: null, chair: false }],
      committers: [
        { id: 'arbustum', name: 'Arbustum', kind: 'pmc', joined: null },
        { id: 'boyau', name: 'Boyau', kind: 'pmc', joined: null },
        { id: 'carrack', name: 'Carrack', kind: 'pmc', joined: null }
      ]
    };

    expect(summary(m, 'Jessica Orn')).toBe(
      'Jessica Orn is a director, holds an office, is on 2 PMCs, chairs 1 of them, sits on a committee and commits to 3 projects.'
    );
  });

  it('says a lone PMC with an article, and that they chair it', () => {
    expect(summary({ ...nothing, pmcs: [pmc('arbustum', true)] }, 'Brian Torphic')).toBe(
      'Brian Torphic is on a PMC and chairs it.'
    );
  });

  it('says every PMC is chaired when each is', () => {
    expect(summary({ ...nothing, pmcs: [pmc('a', true), pmc('b', true)] }, 'bt')).toBe(
      'bt is on 2 PMCs and chairs both.'
    );
    expect(summary({ ...nothing, pmcs: [pmc('a', true), pmc('b', true), pmc('c', true)] }, 'bt')).toBe(
      'bt is on 3 PMCs and chairs all 3.'
    );
  });

  it('says one fact without a list', () => {
    expect(summary({ ...nothing, offices: [{ id: 't', name: 'Treasurer', kind: 'executive-office' }] }, 'Kurt')).toBe(
      'Kurt holds an office.'
    );
  });

  it('says nothing where the roster records them on nothing, for the page to say in its own words', () => {
    expect(summary(nothing, 'jdoe')).toBeUndefined();
    expect(onNothing(nothing)).toBe(true);
    expect(onNothing({ ...nothing, director: { joined: null } })).toBe(false);
  });
});

describe('what a row shows', () => {
  it('shows a day, and a dash for a membership older than its tracking or of no known day', () => {
    expect(since('2024-01-02')).toBe('2024-01-02');
    expect(since('before-tracking')).toBeUndefined();
    expect(since(null)).toBeUndefined();
  });

  it("tells an office's advisory committee from a committee of its own", () => {
    expect(isAdvisory({ id: 'w3c', name: 'W3C Relations', kind: 'additional-office' })).toBe(true);
    expect(isAdvisory({ id: 'concom', name: 'Conferences', kind: 'presidents-committee' })).toBe(false);
  });
});

describe("a committee's chair in the sentence", () => {
  const committee = (id: string, chair = false): Sitting => ({
    id,
    name: id,
    kind: 'presidents-committee',
    joined: null,
    chair
  });

  it('says a chair section 3 does not list among the members chairs the committee, not that they sit on it', () => {
    expect(summary({ ...nothing, committees: [committee('concom', true)] }, 'Liam Green')).toBe(
      'Liam Green chairs a committee.'
    );
    expect(summary({ ...nothing, committees: [committee('a', true), committee('b', true)] }, 'Liam')).toBe(
      'Liam chairs 2 committees.'
    );
  });

  it('says how many of the committees they sit on they chair', () => {
    expect(summary({ ...nothing, committees: [committee('a', true), committee('b')] }, 'Liam')).toBe(
      'Liam sits on 2 committees and chairs 1 of them.'
    );
    expect(summary({ ...nothing, committees: [committee('a')] }, 'Liam')).toBe('Liam sits on a committee.');
  });
});

describe('personApi', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('asks the roster what a person is on, under their uid as one segment of the path', async () => {
    const fetchMock = vi.fn((_url: string, _init: RequestInit) =>
      Promise.resolve(new Response('{}', { status: 200 }))
    );
    vi.stubGlobal('fetch', fetchMock);

    await personApi.memberships('a/b');

    expect(fetchMock).toHaveBeenCalledWith('/api/roster/people/a%2Fb', expect.objectContaining({ method: 'GET' }));
  });
});
