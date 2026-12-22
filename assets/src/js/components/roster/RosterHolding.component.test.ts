import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';

import RosterHolding from '@/js/components/roster/RosterHolding.svelte';
import { settled, slowAnswer } from '@/js/components/roster/slow-answer';
import { ROSTER_CHANGED, type HoldingApi, type RosterBody, type RosterMay } from '@/js/libs/roster-record';

// Who holds a body, as the reader may change it once the roster is of record. Who may resign, appoint
// or change the details is the server's (tests/roster/test_roster_service.py); what is asked here is that the
// page offers each only where the roster says so, names what it gives up, and says what the roster
// answered.

const may = (overrides: Partial<RosterMay> = {}): RosterMay => ({
  uid: 'bt',
  of_record: true,
  committers: { add: false, remove: null },
  invite: false,
  pmc: { add: false, remove: null },
  details: false,
  resign: false,
  appoint_chair: false,
  record_resignation: null,
  private_list: null,
  ...overrides
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const holding = (allowed: RosterMay, body: Partial<RosterBody> = {}, refuse?: string) => {
  const held: RosterBody = { id: 'arbustum', kind: 'pmc', name: 'Arbustum', chair: 'bt', ...body };
  const answer = async () => (refuse === undefined ? json(held) : new Response(refuse, { status: 409 }));
  return {
    body: vi.fn(async () => json(held)),
    may: vi.fn(async () => json(allowed)),
    resign: vi.fn(answer),
    appointChair: vi.fn(answer),
    details: vi.fn(answer),
    fetchUsers: vi.fn(async () => json({ data: [{ uid: 'jdoe', firstname: 'Jane', publicName: 'Jane Doe' }] })),
    named: vi.fn(async () => json([{ uid: 'bt', name: 'Brian Torphic', standing: null }]))
  } satisfies HoldingApi;
};

// a page that is not read again, so that what a change says stays on it
const show = (api: HoldingApi, reload = vi.fn()) =>
  render(RosterHolding, { recordId: 'arbustum', bodyName: 'Arbustum', api, reload });

afterEach(() => {
  vi.restoreAllMocks();
  sessionStorage.clear();
});

describe('who holds a body', () => {
  it('lets the chair resign the chair, on a day, and tells the rest of the page', async () => {
    const api = holding(may({ resign: true }));
    const heard = vi.fn();
    window.addEventListener(ROSTER_CHANGED, heard);
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Resign as chair of Arbustum' }));
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Resign as chair of Arbustum' })
    );

    expect(await screen.findByText('Resign as chair of Arbustum: done.')).toBeTruthy();
    expect(api.resign).toHaveBeenCalledWith('arbustum', expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/));
    expect(heard).toHaveBeenCalled();
    window.removeEventListener(ROSTER_CHANGED, heard);
  });

  it('names what an officer gives up as the office', async () => {
    show(holding(may({ resign: true }), { kind: 'additional-office', holder: 'bt', chair: undefined }));

    expect(await screen.findByRole('button', { name: 'Resign as Arbustum' })).toBeTruthy();
  });

  it("says why the roster refused, in the roster's words", async () => {
    const api = holding(may({ resign: true }), {}, '409 Conflict: bt holds nothing on Arbustum to resign from');
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Resign as chair of Arbustum' }));
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Resign as chair of Arbustum' })
    );

    // in the dialog still open, which is where the reader is looking - not behind its backdrop
    expect(
      await within(screen.getByRole('dialog')).findByText(
        'Could not resign as chair of Arbustum: bt holds nothing on Arbustum to resign from'
      )
    ).toBeTruthy();
  });

  it("lets the President appoint a President's committee's chair from the search", async () => {
    const api = holding(may({ uid: 'jorn', appoint_chair: true }), { kind: 'presidents-committee' });
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Appoint the chair of Arbustum'), 'jane');
    await user.click(await screen.findByRole('button', { name: /Jane Doe/ }));
    await user.click(screen.getByRole('button', { name: 'Appoint chair' }));

    expect(await screen.findByText('Chair appointed: Jane Doe.')).toBeTruthy();
    expect(api.appointChair).toHaveBeenCalledWith('arbustum', 'jdoe');
  });

  it('opens the details as the roster holds them, and saves what was changed', async () => {
    const api = holding(may({ details: true }), { description: 'Trees', site: 'https://arbustum.apache.org/' });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Edit details' }));
    const description = await screen.findByLabelText('Description');
    expect((description as HTMLTextAreaElement).value).toBe('Trees');
    await user.clear(description);
    await user.type(description, 'Shrubs');
    await user.click(screen.getByRole('button', { name: 'Save details' }));

    expect(await screen.findByText('Details saved.')).toBeTruthy();
    // only what changed: the write sets every field it is sent
    expect(api.details).toHaveBeenCalledWith('arbustum', { description: 'Shrubs' });
  });
});

describe('after the change', () => {
  it('still says the resignation was made once the roster offers nothing more', async () => {
    const api = holding(may({ resign: true }));
    api.may.mockResolvedValueOnce(json(may({ resign: true }))).mockResolvedValue(json(may()));
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Resign as chair of Arbustum' }));
    await user.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Resign as chair of Arbustum' })
    );

    expect(await screen.findByText('Resign as chair of Arbustum: done.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Resign as chair of Arbustum' })).toBeNull();
  });

  it('sends one resignation however often its button is pressed while the roster is read again', async () => {
    const api = holding(may({ resign: true }));
    let releaseRead: () => void = () => undefined;
    api.may
      .mockResolvedValueOnce(json(may({ resign: true })))
      .mockImplementationOnce(() => new Promise((resolve) => (releaseRead = () => resolve(json(may())))));
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Resign as chair of Arbustum' }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Resign as chair of Arbustum' }));
    await vi.waitFor(() => expect(api.may).toHaveBeenCalledTimes(2));
    await user.click(within(dialog).getByRole('button', { name: /Resign|Resigning/ }));
    releaseRead();

    expect(await screen.findByText('Resign as chair of Arbustum: done.')).toBeTruthy();
    expect(api.resign).toHaveBeenCalledTimes(1);
  });

  it('sends the details trimmed', async () => {
    const api = holding(may({ details: true }), { description: 'Trees', site: 'https://arbustum.apache.org/' });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Edit details' }));
    const description = await screen.findByLabelText('Description');
    await user.clear(description);
    await user.type(description, '  Shrubs  ');
    await user.click(screen.getByRole('button', { name: 'Save details' }));

    expect(await screen.findByText('Details saved.')).toBeTruthy();
    expect(api.details).toHaveBeenCalledWith('arbustum', { description: 'Shrubs' });
  });

  it('sends nothing where a field was emptied beside one that was changed, and says why', async () => {
    const api = holding(may({ details: true }), { description: 'Trees', site: 'https://arbustum.apache.org/' });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Edit details' }));
    const description = await screen.findByLabelText('Description');
    await user.clear(description);
    await user.type(description, 'Shrubs');
    await user.clear(screen.getByLabelText('Website'));
    await user.click(screen.getByRole('button', { name: 'Save details' }));

    expect(await screen.findByText('A website cannot be taken away here: write a new one, or Cancel.')).toBeTruthy();
    expect(api.details).not.toHaveBeenCalled();
  });
});

describe('the page around it', () => {
  it('is read again after a change, whose General card the server drew, and says what the change did', async () => {
    const api = holding(may({ details: true }), { description: 'Trees' });
    const reload = vi.fn();
    const before = show(api, reload);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Edit details' }));
    const description = await screen.findByLabelText('Description');
    await user.clear(description);
    await user.type(description, 'Shrubs');
    await user.click(screen.getByRole('button', { name: 'Save details' }));
    await waitFor(() => expect(reload).toHaveBeenCalledOnce());
    before.unmount();
    show(api);

    expect(await screen.findByText('Details saved.')).toBeTruthy();
  });

  it('says why nothing was saved where a field was only emptied, rather than close', async () => {
    const api = holding(may({ details: true }), { description: 'Trees', site: 'https://arbustum.apache.org/' });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Edit details' }));
    await user.clear(await screen.findByLabelText('Website'));
    await user.click(screen.getByRole('button', { name: 'Save details' }));

    expect(await screen.findByText('A website cannot be taken away here: write a new one, or Cancel.')).toBeTruthy();
    expect(api.details).not.toHaveBeenCalled();
  });

  it('says a failed read without an alarm, since most readers may change nothing here', async () => {
    const api = holding(may());
    api.body.mockImplementation(async () => new Response('the roster is down', { status: 503 }));
    show(api);

    expect(await screen.findByText(/Could not read what you may change on Arbustum/)).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe("somebody else's resignation", () => {
  it("lets the Secretary record the chair's resignation from their letter, by the name BAT shows", async () => {
    const api = holding(may({ uid: 'dle', record_resignation: 'bt' }));
    // once it is recorded the chair is vacant, and nobody's resignation is left to record
    let recorded = false;
    api.resign.mockImplementation(async () => ((recorded = true), json({ id: 'arbustum' })));
    api.may.mockImplementation(async () => json(may({ uid: 'dle', record_resignation: recorded ? null : 'bt' })));
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: "Record Brian Torphic's resignation" }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/Brian Torphic \(bt\) gives up the chair of Arbustum/)).toBeTruthy();
    await user.click(within(dialog).getByRole('button', { name: 'Record resignation' }));

    expect(
      await screen.findByText('Resignation recorded: Brian Torphic no longer holds the chair of Arbustum.')
    ).toBeTruthy();
    expect(api.resign).toHaveBeenCalledWith('arbustum', expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), 'bt');
    expect(screen.queryByRole('button', { name: /Record .* resignation/ })).toBeNull();
  });

  it('records the day the letter gives, and names what an officer gave up as the office', async () => {
    const api = holding(may({ uid: 'dle', record_resignation: 'bt' }), {
      kind: 'executive-office',
      holder: 'bt',
      chair: undefined
    });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: "Record Brian Torphic's resignation" }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/gives up the office of Arbustum/)).toBeTruthy();
    const day = within(dialog).getByLabelText('Left');
    await user.clear(day);
    await user.type(day, '2025-06-01');
    await user.click(within(dialog).getByRole('button', { name: 'Record resignation' }));

    expect(api.resign).toHaveBeenCalledWith('arbustum', '2025-06-01', 'bt');
  });

  it('asks for the day rather than take it to be today', async () => {
    const api = holding(may({ uid: 'dle', record_resignation: 'bt' }));
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: "Record Brian Torphic's resignation" }));
    const dialog = await screen.findByRole('dialog');
    await user.clear(within(dialog).getByLabelText('Left'));
    await user.click(within(dialog).getByRole('button', { name: 'Record resignation' }));

    expect(await within(dialog).findByText('Give the day Brian Torphic left, as their letter says.')).toBeTruthy();
    expect(api.resign).not.toHaveBeenCalled();
  });

  it('names the person by uid where the name cannot be had', async () => {
    const api = holding(may({ uid: 'dle', record_resignation: 'bt' }));
    api.named.mockImplementation(async () => new Response('503 Service Unavailable', { status: 503 }));
    show(api);

    expect(await screen.findByRole('button', { name: "Record bt's resignation" })).toBeTruthy();
  });

  it('offers nobody where the roster names nobody', async () => {
    show(holding(may({ uid: 'dle', details: true })));

    await screen.findByRole('button', { name: 'Edit details' });
    expect(screen.queryByRole('button', { name: /resignation/ })).toBeNull();
  });
});

describe('a refusal said after a newer reading answered', () => {
  it('leaves what the newer reading answered', async () => {
    const api = holding(may({ details: true }));
    api.body.mockResolvedValueOnce(new Response('503 Service Unavailable: first', { status: 503 }));
    show(api);
    await screen.findByText(/Could not read what you may change on Arbustum: first/);

    const slow = slowAnswer(503);
    api.body.mockResolvedValueOnce(slow.response);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByText(/Could not read/)).toBeNull());

    slow.say('503 Service Unavailable: stale');
    await settled();
    expect(screen.queryByText(/Could not read/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Edit details' })).toBeTruthy();
  });
});
