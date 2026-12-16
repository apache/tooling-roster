import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  circleOn,
  currentMembers,
  historyApi,
  listedMembers,
  holdingApi,
  mayRemove,
  pmcTooRefused,
  onRosterChanged,
  optional,
  refusal,
  ROSTER_CHANGED,
  rosterApi,
  rosterChanged,
  resignation,
  today,
  voteArchiveUrl,
  type RosterBody,
  type RosterMay
} from '@/js/libs/roster-record';

const BODY: RosterBody = {
  id: 'arbustum',
  kind: 'pmc',
  name: 'Arbustum',
  pmc: [
    { uid: 'zed', joined: '2020-01-01' },
    { uid: 'amy', joined: '2019-05-02' },
    { uid: 'gone', joined: '2018-01-01', left: '2021-03-04' }
  ]
};

const MAY: RosterMay = {
  uid: 'amy',
  of_record: true,
  committers: { add: true, remove: null },
  pmc: { add: false, remove: 'self' },
  details: false,
  resign: false,
  appoint_chair: false,
  record_resignation: null,
  private_list: null,
  invite: false
};

describe('currentMembers', () => {
  it('lists who has not left, by uid', () => {
    expect(currentMembers(BODY, 'pmc')?.map((m) => m.uid)).toEqual(['amy', 'zed']);
  });

  it('is null for a list the roster does not track for the body', () => {
    expect(currentMembers(BODY, 'committers')).toBeNull();
  });

  it('is nobody, not null, for a PMC list the record leaves out while nobody is on it', () => {
    expect(currentMembers({ ...BODY, pmc: undefined }, 'pmc')).toEqual([]);
  });
});

describe('circleOn', () => {
  it("reads what the page marks the list as, and a PMC's for anything else", () => {
    expect(circleOn('committee')).toBe('committee');
    expect(circleOn('advisory committee')).toBe('advisory committee');
    expect(circleOn('PMC')).toBe('PMC');
    expect(circleOn(undefined)).toBe('PMC');
    expect(circleOn('nonsense')).toBe('PMC');
  });
});

describe('listedMembers', () => {
  const LEGAL: RosterBody = {
    id: 'legal',
    kind: 'board-committee',
    name: 'Legal Affairs',
    chair: 'bob',
    pmc: BODY.pmc
  };
  const uids = (members: ReturnType<typeof listedMembers>) => members?.map((m) => m.uid);

  it("lists a committee's chair first where the record holds them among no members", () => {
    expect(uids(listedMembers(LEGAL, 'pmc', 'committee'))).toEqual(['bob', 'amy', 'zed']);
    expect(uids(listedMembers({ ...LEGAL, pmc: undefined }, 'pmc', 'committee'))).toEqual(['bob']);
  });

  it('lists the chair once where the record holds them too', () => {
    expect(uids(listedMembers({ ...LEGAL, chair: 'zed' }, 'pmc', 'committee'))).toEqual(['amy', 'zed']);
  });

  it('adds nobody to a PMC, to committers, or for a vacant or missing chair', () => {
    expect(uids(listedMembers(LEGAL, 'pmc', 'PMC'))).toEqual(['amy', 'zed']);
    expect(listedMembers(LEGAL, 'committers', 'committee')).toBeNull();
    expect(uids(listedMembers({ ...LEGAL, chair: 'notinavail' }, 'pmc', 'committee'))).toEqual(['amy', 'zed']);
    expect(uids(listedMembers({ ...LEGAL, chair: undefined }, 'pmc', 'committee'))).toEqual(['amy', 'zed']);
  });
});

describe('mayRemove', () => {
  it('lets whoever may remove any committer take anybody off, and nobody without it', () => {
    expect(mayRemove(MAY, 'committers', 'amy')).toBe(false);
    expect(mayRemove({ ...MAY, committers: { add: true, remove: 'any' } }, 'committers', 'zed')).toBe(true);
  });

  it('lets a committer take themselves off the committers, and nobody else', () => {
    const committer = { ...MAY, committers: { add: false, remove: 'self' as const } };
    expect(mayRemove(committer, 'committers', 'amy')).toBe(true);
    expect(mayRemove(committer, 'committers', 'zed')).toBe(false);
  });

  it('lets the chair leave the committers, which the PMC rule about the chair does not touch', () => {
    const chair = { ...MAY, committers: { add: true, remove: 'any' as const } };
    expect(mayRemove(chair, 'committers', 'amy', 'amy')).toBe(true);
  });

  it('lets a member who may only leave take themselves off the PMC, and nobody else', () => {
    expect(mayRemove(MAY, 'pmc', 'amy')).toBe(true);
    expect(mayRemove(MAY, 'pmc', 'zed')).toBe(false);
  });

  it('lets whoever may remove anybody take anybody off, and nobody take anybody off without it', () => {
    expect(mayRemove({ ...MAY, pmc: { add: true, remove: 'any' } }, 'pmc', 'zed')).toBe(true);
    expect(mayRemove({ ...MAY, pmc: { add: true, remove: null } }, 'pmc', 'amy')).toBe(false);
  });
});

describe('today', () => {
  it('is the UTC day, which is the one the server counts', () => {
    expect(today(new Date('2026-11-10T23:30:00-05:00'))).toBe('2026-11-11');
  });
});

describe('voteArchiveUrl', () => {
  it('searches the list on lists.apache.org for the last 30 days, by VOTE in the subject', () => {
    expect(voteArchiveUrl('private@arbustum.apache.org')).toBe(
      'https://lists.apache.org/list?private@arbustum.apache.org:lte=30d:&header_subject=VOTE'
    );
  });
});

describe('refusal', () => {
  it('drops the status line the server prefixes to what it says', async () => {
    expect(await refusal(new Response('409 Conflict: already a committer', { status: 409 }))).toBe(
      'already a committer'
    );
  });

  it('falls back to the status where the server says nothing', async () => {
    expect(await refusal(new Response('', { status: 403, statusText: 'Forbidden' }))).toBe('403 Forbidden');
  });
});

describe('rosterApi', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(new Response('{}', { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const lastCall = () => fetchMock.mock.calls.at(-1) as [string, RequestInit];

  it('asks for a body, and what the reader may do with it, under its id', async () => {
    await rosterApi.body('a/b');
    expect(lastCall()[0]).toBe('/api/roster/record/a%2Fb');
    await rosterApi.may('arbustum');
    expect(lastCall()[0]).toBe('/api/roster/record/arbustum/may');
  });

  it('asks for names by uid, one parameter each', async () => {
    await rosterApi.named(['amy', 'zed']);
    expect(lastCall()[0]).toBe('/api/roster/named?uid=amy&uid=zed');
  });

  it('adds with the day joined in the body, and removes with the day left in the query', async () => {
    await rosterApi.add('arbustum', 'pmc', 'amy', '2026-11-10');
    expect(lastCall()[0]).toBe('/api/roster/record/arbustum/pmc');
    expect(lastCall()[1].method).toBe('POST');
    expect(JSON.parse(lastCall()[1].body as string)).toEqual({ uid: 'amy', joined: '2026-11-10' });

    await rosterApi.add('arbustum', 'committers', 'amy', '2026-11-10', '  https://lists.apache.org/thread/x  ');
    expect(JSON.parse(lastCall()[1].body as string)).toEqual({
      uid: 'amy',
      joined: '2026-11-10',
      vote: 'https://lists.apache.org/thread/x'
    });
    await rosterApi.add('arbustum', 'committers', 'amy', '2026-11-10', '   ');
    expect(JSON.parse(lastCall()[1].body as string)).toEqual({ uid: 'amy', joined: '2026-11-10' });

    await rosterApi.remove('arbustum', 'committers', 'a b', '2026-11-10');
    expect(lastCall()[0]).toBe('/api/roster/record/arbustum/committers/a%20b?left=2026-11-10');
    expect(lastCall()[1].method).toBe('DELETE');
  });

  it('asks for the PMC too only where a committer leaving chose it', async () => {
    await rosterApi.remove('arbustum', 'committers', 'amy', '2026-11-10', true);
    expect(lastCall()[0]).toBe('/api/roster/record/arbustum/committers/amy?left=2026-11-10&also=pmc');
    await rosterApi.remove('arbustum', 'committers', 'amy', '', true);
    expect(lastCall()[0]).toBe('/api/roster/record/arbustum/committers/amy?also=pmc');
    await rosterApi.remove('arbustum', 'committers', 'amy', '', false);
    expect(lastCall()[0]).toBe('/api/roster/record/arbustum/committers/amy');
  });

  it('searches users by the term typed', async () => {
    await rosterApi.fetchUsers('am');
    expect(lastCall()[0]).toContain('/api/roster/accounts');
    expect(lastCall()[0]).toContain('am');
  });
});

describe('historyApi', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(new Response('[]', { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("asks for a body's events under its id, and names as the roster page does", async () => {
    await historyApi.events('a/b');
    expect((fetchMock.mock.calls.at(-1) as [string])[0]).toBe('/api/roster/record/a%2Fb/events');
    await historyApi.named(['amy']);
    expect((fetchMock.mock.calls.at(-1) as [string])[0]).toBe('/api/roster/named?uid=amy');
  });
});

describe('rosterChanged', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('says on the window which body changed, for the rest of the page to read it again', () => {
    vi.stubGlobal('window', new EventTarget());
    const heard: unknown[] = [];
    window.addEventListener(ROSTER_CHANGED, (event) => heard.push((event as CustomEvent).detail));

    rosterChanged('arbustum');

    expect(heard).toEqual(['arbustum']);
  });
});

describe('pmcTooRefused', () => {
  it('lets a member who may leave the PMC leave it with the committers', () => {
    expect(pmcTooRefused(MAY, 'zed', 'Arbustum')).toBeUndefined();
  });

  it('says the PMC is changed in committee-info.txt before the roster is of record', () => {
    expect(pmcTooRefused({ ...MAY, of_record: false, pmc: { add: false, remove: null } }, 'zed', 'Arbustum')).toBe(
      'The PMC itself is changed in committee-info.txt until the roster is of record.'
    );
  });

  it('tells the chair to resign the chair first', () => {
    expect(pmcTooRefused({ ...MAY, pmc: { add: true, remove: null } }, 'amy', 'Arbustum')).toBe(
      'You chair the PMC of Arbustum: resign the chair first, then leave the PMC.'
    );
  });

  it('says so where the roster lets them leave nothing', () => {
    expect(pmcTooRefused({ ...MAY, pmc: { add: false, remove: null } }, 'zed', 'Arbustum')).toBe(
      'The roster does not let you leave the PMC of Arbustum.'
    );
  });
});

describe('mayRemove and the chair', () => {
  it('never offers to take the chair off the PMC, whoever may remove anybody', () => {
    const anybody = { ...MAY, pmc: { add: true, remove: 'any' as const } };
    expect(mayRemove(anybody, 'pmc', 'zed', 'zed')).toBe(false);
    expect(mayRemove(anybody, 'pmc', 'amy', 'zed')).toBe(true);
  });
});

describe('holdingApi', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(new Response('{}', { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const lastCall = () => fetchMock.mock.calls.at(-1) as [string, RequestInit];
  const bodyOf = () => JSON.parse(lastCall()[1].body as string) as unknown;

  it('resigns with the day left, and with none where it was left empty', async () => {
    await holdingApi.resign('arbustum', '2026-11-10');
    expect([lastCall()[0], lastCall()[1].method, bodyOf()]).toEqual([
      '/api/roster/record/arbustum/resign',
      'POST',
      { left: '2026-11-10' }
    ]);
    await holdingApi.resign('arbustum', '');
    expect(bodyOf()).toEqual({});
    await holdingApi.resign('arbustum', '2026-11-10', 'zed');
    expect(bodyOf()).toEqual({ uid: 'zed', left: '2026-11-10' });
  });

  it('appoints a chair with PUT, and edits details with PATCH', async () => {
    await holdingApi.appointChair('arbustum', 'amy');
    expect([lastCall()[0], lastCall()[1].method, bodyOf()]).toEqual([
      '/api/roster/record/arbustum/chair',
      'PUT',
      { uid: 'amy' }
    ]);
    await holdingApi.details('arbustum', { description: 'Shrubs' });
    expect([lastCall()[0], lastCall()[1].method, bodyOf()]).toEqual([
      '/api/roster/record/arbustum',
      'PATCH',
      { description: 'Shrubs' }
    ]);
  });
});

describe('resignation', () => {
  it('names what is given up: a seat on the board, an office, or a chair', () => {
    expect(resignation('board', 'Board of Directors')).toBe('Resign from the board');
    expect(resignation('office', 'Treasurer')).toBe('Resign as Treasurer');
    expect(resignation('presidents_committee_office', 'Brand Management')).toBe('Resign as Brand Management');
    expect(resignation('pmc', 'Arbustum')).toBe('Resign as chair of Arbustum');
  });
});

describe('optional', () => {
  it('is the answer where there is one, and nothing where the request failed or was refused', async () => {
    expect(await optional<{ a: number }>(() => Promise.resolve(new Response('{"a":1}', { status: 200 })))).toEqual({
      a: 1
    });
    expect(await optional(() => Promise.resolve(new Response('no', { status: 403 })))).toBeUndefined();
    expect(await optional(() => Promise.reject(new TypeError('offline')))).toBeUndefined();
  });
});

describe('onRosterChanged', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("hears only its own body's changes, until it is told to stop", () => {
    vi.stubGlobal('window', new EventTarget());
    let heard = 0;
    const stop = onRosterChanged('arbustum', () => heard++);

    rosterChanged('other');
    rosterChanged('arbustum');
    stop();
    rosterChanged('arbustum');

    expect(heard).toBe(1);
  });
});
