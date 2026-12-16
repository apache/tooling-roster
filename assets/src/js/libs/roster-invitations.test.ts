import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { invitationApi, invitee, mayWithdraw, stateOf, type Invitation } from '@/js/libs/roster-invitations';

const invitation = (overrides: Partial<Invitation>): Invitation => ({
  id: 'inv-0123456789abcdef',
  name: 'Ann One',
  email: 'ann@example.org',
  pmc: false,
  vote: null,
  by: 'amy',
  at: '2026-11-10T09:00:00+00:00',
  state: 'invited',
  stateAt: null,
  mailed: true,
  uid: null,
  ...overrides
});

describe('invitationApi', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(new Response('{}', { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const lastCall = () => fetchMock.mock.calls.at(-1) as [string, RequestInit];
  const INVITING = { name: 'Ann One', email: 'ann@example.org', pmc: true };

  it("reads what the member may do, and the body's invitations, under its id", async () => {
    await invitationApi.may('a/b');
    expect(lastCall()[0]).toBe('/api/roster/record/a%2Fb/may');
    await invitationApi.list('arbustum');
    expect([lastCall()[0], lastCall()[1].method]).toEqual(['/api/roster/record/arbustum/invitations', 'GET']);
  });

  it('drafts the mail and invites with the same request, to two places', async () => {
    await invitationApi.draft('arbustum', INVITING);
    expect([lastCall()[0], lastCall()[1].method]).toEqual(['/api/roster/record/arbustum/invitations/draft', 'POST']);
    expect(JSON.parse(lastCall()[1].body as string)).toEqual(INVITING);
    await invitationApi.invite('arbustum', INVITING);
    expect([lastCall()[0], lastCall()[1].method]).toEqual(['/api/roster/record/arbustum/invitations', 'POST']);
  });

  it('withdraws one invitation by its id', async () => {
    await invitationApi.withdraw('arbustum', 'inv-0123456789abcdef');
    expect([lastCall()[0], lastCall()[1].method]).toEqual([
      '/api/roster/record/arbustum/invitations/inv-0123456789abcdef/withdraw',
      'POST'
    ]);
  });
});

describe('stateOf', () => {
  it('says whether an invitation went, or was kept for the member to send', () => {
    expect(stateOf(invitation({}))).toBe('Invited');
    expect(stateOf(invitation({ mailed: false }))).toBe('Kept, not sent');
  });

  it('names each later state, and passes one it does not know through as it is', () => {
    expect(stateOf(invitation({ state: 'icla-filed' }))).toBe('ICLA filed');
    expect(stateOf(invitation({ state: 'account-created' }))).toBe('Account created');
    expect(stateOf(invitation({ state: 'withdrawn' }))).toBe('Withdrawn');
    expect(stateOf(invitation({ state: 'something-new' }))).toBe('something-new');
  });
});

describe('mayWithdraw', () => {
  it('is only before the invitation is accepted', () => {
    expect(mayWithdraw(invitation({}))).toBe(true);
    expect(mayWithdraw(invitation({ state: 'icla-filed' }))).toBe(false);
    expect(mayWithdraw(invitation({ state: 'withdrawn' }))).toBe(false);
  });
});

describe('invitee', () => {
  it('is the name, then the account it led to once the name is erased, then says it was erased', () => {
    expect(invitee(invitation({}))).toBe('Ann One');
    expect(invitee(invitation({ uid: 'annone' }))).toBe('Ann One');
    expect(invitee(invitation({ name: null, uid: 'annone' }))).toBe('annone');
    expect(invitee(invitation({ name: null }))).toBe('Name erased');
  });
});
