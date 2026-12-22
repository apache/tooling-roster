import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';

import RosterInvitations from '@/js/components/roster/RosterInvitations.svelte';
import { settled, slowAnswer } from '@/js/components/roster/slow-answer';
import type { RosterMay } from '@/js/libs/roster-record';
import type { Draft, Invitation, InvitationApi } from '@/js/libs/roster-invitations';

// A PMC's invitations, as its page shows them to whoever may invite. Who may, what the mail says and where
// it is kept are the server's (tests/roster/test_roster_invitations.py); what is asked here is that the page
// shows the list only to them, shows the mail before it goes, and says what became of it.

const may = (add: boolean, privateList: string | null = null): RosterMay => ({
  uid: 'bt',
  of_record: false,
  committers: { add: true, remove: null },
  invite: add,
  pmc: { add: false, remove: null },
  details: false,
  resign: false,
  appoint_chair: false,
  record_resignation: null,
  private_list: privateList
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const invitation = (overrides: Partial<Invitation> = {}): Invitation => ({
  id: 'inv-1',
  name: 'Jane Doe',
  email: 'jane@example.org',
  pmc: false,
  vote: null,
  by: 'bt',
  at: '2025-06-20T10:00:00+00:00',
  state: 'invited',
  stateAt: null,
  mailed: true,
  uid: null,
  ...overrides
});

const DRAFT: Draft = {
  from: 'Brian Torphic <bt@apache.org>',
  to: 'Jane Doe <jane@example.org>',
  cc: 'private@arbustum.apache.org',
  subject: 'Invitation to become a committer of Apache Arbustum',
  text: 'Dear Jane Doe,\n\nCongratulations!\n'
};

const holding = (allowed: boolean, held: Invitation[] = [], mailed = true) => {
  let listed = held;
  return {
    may: vi.fn(async () => json(may(allowed))),
    list: vi.fn(async () => json(listed)),
    draft: vi.fn(async () => json(DRAFT)),
    invite: vi.fn(async () => {
      const kept = invitation({ mailed });
      listed = [kept, ...listed];
      return json({ ...kept, text: DRAFT.text });
    }),
    withdraw: vi.fn(async (_id: string, which: string) => {
      // as the roster does: the name and address go with the invitation
      listed = listed.map((i) => (i.id === which ? { ...i, state: 'withdrawn', name: null, email: null } : i));
      return json(listed.find((i) => i.id === which));
    })
  } satisfies InvitationApi;
};

const show = (api: InvitationApi) => render(RosterInvitations, { recordId: 'arbustum', bodyName: 'Arbustum', api });

const fillIn = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.type(await screen.findByLabelText('Name'), 'Jane Doe');
  await user.type(screen.getByLabelText('Email'), 'jane@example.org');
  await user.click(screen.getByLabelText('Offer the PMC seat as well'));
  await user.type(screen.getByLabelText('Vote'), 'https://lists.apache.org/thread/abc');
  await user.click(screen.getByRole('button', { name: 'Read the invitation' }));
};

afterEach(() => vi.restoreAllMocks());

describe("a PMC's invitations", () => {
  it('draws nothing for a reader who may not invite, and does not ask for the list', async () => {
    const api = holding(false);
    const { container } = show(api);

    // the answer read and acted on, not merely asked for: the card follows it
    await vi.waitFor(() => expect(api.may).toHaveBeenCalled());
    await api.may.mock.results[0]!.value;
    await new Promise((settled) => setTimeout(settled, 20));
    expect(container.textContent?.trim()).toBe('');
    expect(api.list).not.toHaveBeenCalled();
  });

  it('says so where it cannot ask whether the reader may invite', async () => {
    const api = holding(true);
    api.may.mockResolvedValueOnce(new Response('500 Internal Server Error: down', { status: 500 }));
    show(api);

    expect(await screen.findByText(/Could not ask whether you may invite to Arbustum/)).toBeTruthy();
  });

  it('links the vote field to the last 30 days of VOTE threads on the private list the roster names', async () => {
    const api = holding(true);
    api.may.mockImplementation(async () => json(may(true, 'private@arbustum.apache.org')));
    show(api);

    await screen.findByLabelText('Vote');
    const archive = screen.getByRole('link', { name: /VOTE threads of the last 30 days/ });
    expect(archive.getAttribute('href')).toBe(
      'https://lists.apache.org/list?private@arbustum.apache.org:lte=30d:&header_subject=VOTE'
    );
    expect(archive.textContent).toContain('private@arbustum.apache.org');
    expect([archive.getAttribute('target'), archive.getAttribute('rel')]).toEqual(['_blank', 'noopener noreferrer']);
  });

  it('offers no archive where the roster knows no private list', async () => {
    show(holding(true));

    await screen.findByLabelText('Vote');
    expect(screen.queryByRole('link', { name: /VOTE threads/ })).toBeNull();
  });

  it("names who invited somebody, by uid, linked to the roster's page of them", async () => {
    show(holding(true, [invitation()]));

    const row = (await screen.findByText('Jane Doe')).closest('tr')!;
    expect(within(row).getByRole('link', { name: 'bt' }).getAttribute('href')).toBe('/people/bt');
  });

  it('sends what the member read, though the form changed while it was being drafted', async () => {
    const api = holding(true);
    let answerDraft: () => void = () => undefined;
    api.draft.mockImplementationOnce(() => new Promise((resolve) => (answerDraft = () => resolve(json(DRAFT)))));
    show(api);
    const user = userEvent.setup();

    await fillIn(user);
    await user.type(screen.getByLabelText('Email'), 'x');
    answerDraft();
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Send invitation' }));

    await screen.findByText('Invitation sent to Jane Doe.');
    expect(api.invite).toHaveBeenCalledWith('arbustum', expect.objectContaining({ email: 'jane@example.org' }));
  });

  it('shows the mail before it goes, sends what was filled in, and says it went', async () => {
    const api = holding(true);
    show(api);
    const user = userEvent.setup();

    await fillIn(user);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('private@arbustum.apache.org')).toBeTruthy();
    expect(within(dialog).getByText(/Congratulations!/)).toBeTruthy();
    expect(api.invite).not.toHaveBeenCalled();
    await user.click(within(dialog).getByRole('button', { name: 'Send invitation' }));

    expect(await screen.findByText('Invitation sent to Jane Doe.')).toBeTruthy();
    expect(api.invite).toHaveBeenCalledWith('arbustum', {
      name: 'Jane Doe',
      email: 'jane@example.org',
      pmc: true,
      vote: 'https://lists.apache.org/thread/abc'
    });
    expect((screen.getByLabelText('Name') as HTMLInputElement).value).toBe('');
    expect(within(screen.getByRole('table')).getByText('Jane Doe')).toBeTruthy();
  });

  it('gives the member the text to send where BAT had no mail server', async () => {
    show(holding(true, [], false));
    const user = userEvent.setup();

    await fillIn(user);
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Send invitation' }));

    const unsent = (await screen.findByText('Send this yourself')).closest<HTMLElement>('[role="dialog"]')!;
    expect(within(unsent).getByText(/BAT has no mail server/)).toBeTruthy();
    expect(within(unsent).getByText(/Congratulations!/)).toBeTruthy();
  });

  it("says why the roster refused, in the roster's words", async () => {
    const api = holding(true);
    api.draft.mockResolvedValueOnce(
      new Response('409 Conflict: jane@example.org is the address of janed, who has an account', { status: 409 })
    );
    show(api);

    await fillIn(userEvent.setup());

    expect(await screen.findByText(/who has an account/)).toBeTruthy();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('lists what became of each, and withdraws an open one', async () => {
    const api = holding(true, [
      invitation(),
      invitation({ id: 'inv-2', name: 'Old Hand', state: 'account-created', uid: 'oldhand' }),
      invitation({ id: 'inv-3', name: null, email: null, state: 'icla-filed', uid: 'midway' })
    ]);
    show(api);

    const open = (await screen.findByText('Jane Doe')).closest('tr')!;
    const closed = screen.getByText('Old Hand').closest('tr')!;
    expect(within(closed).getByText('Account created')).toBeTruthy();
    expect(within(closed).queryByRole('button')).toBeNull();
    const accepted = screen.getByText('midway').closest('tr')!;
    expect(within(accepted).getByText('ICLA filed')).toBeTruthy();
    expect(within(accepted).queryByRole('button'), 'accepted, it is not withdrawn').toBeNull();
    await userEvent.setup().click(within(open).getByRole('button', { name: 'Withdraw the invitation to Jane Doe' }));

    expect(await screen.findByText('Invitation to Jane Doe withdrawn.')).toBeTruthy();
    expect(api.withdraw).toHaveBeenCalledWith('arbustum', 'inv-1');
    const withdrawn = screen.getByText('Name erased').closest('tr')!;
    expect(within(withdrawn).getByText('Withdrawn')).toBeTruthy();
    expect(within(withdrawn).getByText('erased once accepted or withdrawn')).toBeTruthy();
  });
});

describe('a refusal said after a newer reading answered', () => {
  for (const asked of ['may', 'list'] as const) {
    it(`leaves what the newer reading answered, where the ${asked} reading was refused`, async () => {
      const api = holding(true);
      api[asked].mockResolvedValueOnce(new Response('503 Service Unavailable: first', { status: 503 }));
      show(api);
      await screen.findByText(/first/);

      const slow = slowAnswer(503);
      api[asked].mockResolvedValueOnce(slow.response);
      await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
      await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
      await waitFor(() => expect(screen.queryByText(/Could not/)).toBeNull());

      slow.say('503 Service Unavailable: stale');
      await settled();
      expect(screen.queryByText(/Could not/)).toBeNull();
      expect(screen.getByText('No invitations')).toBeTruthy();
    });
  }

  it('keeps the refusal of a newer reading when an older list arrives last', async () => {
    const api = holding(true, [invitation({ mailed: true })]);
    api.list.mockResolvedValueOnce(new Response('503 Service Unavailable: first', { status: 503 }));
    show(api);
    await screen.findByText(/first/);

    // the second reading is answered, and its list arrives only after a third reading was refused
    const slow = slowAnswer(200);
    api.list.mockResolvedValueOnce(slow.response);
    await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    api.list.mockResolvedValueOnce(new Response('503 Service Unavailable: newer', { status: 503 }));
    await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    await screen.findByText(/Could not read the invitations to Arbustum: newer/);

    slow.say('[]');
    await settled();
    expect(screen.getByText(/Could not read the invitations to Arbustum: newer/)).toBeTruthy();
  });
});

describe('a reader who may no longer invite', () => {
  it('is shown nothing an older reading left, the card with it', async () => {
    const api = holding(true);
    api.list.mockResolvedValueOnce(new Response('503 Service Unavailable: down', { status: 503 }));
    show(api);
    await screen.findByText(/Could not read the invitations to Arbustum: down/);

    api.may.mockResolvedValueOnce(json(may(false)));
    await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);

    await waitFor(() => expect(screen.queryByText(/Could not/)).toBeNull());
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
    expect(screen.queryByRole('heading', { name: 'Invitations' })).toBeNull();
    expect(api.may).toHaveBeenCalledTimes(2);
  });

  it('keeps the card a newer reading drew when an older one answers that nobody may invite', async () => {
    const api = holding(true);
    api.may.mockResolvedValueOnce(new Response('503 Service Unavailable: first', { status: 503 }));
    show(api);
    await screen.findByText(/first/);

    // the second reading's answer arrives only after a third reading drew the card
    const slow = slowAnswer(200);
    api.may.mockResolvedValueOnce(slow.response);
    await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    await userEvent.click(screen.getAllByRole('button', { name: 'Retry' })[0]);
    expect(await screen.findByRole('heading', { name: 'Invitations' })).toBeTruthy();

    slow.say(JSON.stringify(may(false)));
    await settled();
    expect(screen.getByRole('heading', { name: 'Invitations' })).toBeTruthy();
  });
});
