import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';

import RosterReadbacks from '@/js/components/roster/RosterReadbacks.svelte';
import type { Readback, ReadbacksApi } from '@/js/libs/roster-readbacks';

// The edits the roster read back from committee-info, as its route answers them. What the roster finds and which
// decision it matches is the server's (tests/roster/test_roster_readback.py); what is asked here is that each row
// says what changed and what was found for it, and that a decision not found reads differently from one not looked
// for.

const row = (bodyName: string, extra: Partial<Readback> = {}): Readback => ({
  at: '2026-11-20T09:30:00+00:00',
  bodyId: bodyName.toLowerCase(),
  bodyName,
  change: 'ended',
  summary: 'no longer listed as a PMC',
  was: null,
  now: null,
  decisionTitle: null,
  decisionAgenda: null,
  decisionSaysWho: false,
  checked: true,
  ...extra
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const answering = (rows: Readback[] | Response) =>
  ({
    readbacks: vi.fn(async () => (rows instanceof Response ? rows : json(rows))),
    named: vi.fn(async () => json([{ uid: 'bt', name: 'Brian Torphic' }]))
  }) satisfies ReadbacksApi;

const AGENDA = 'https://agenda.example.org';

const show = (api: ReadbacksApi, agendaAt?: string) => render(RosterReadbacks, { agendaAt, api });

afterEach(() => vi.restoreAllMocks());

describe('what the roster read back', () => {
  it('names who held a seat before and after, and links the meeting of the decision found', async () => {
    show(
      answering([
        row('Arbustum', {
          change: 'chair',
          was: 'zulalila',
          now: 'bt',
          decisionTitle: 'Change the Apache Arbustum Project Chair',
          decisionAgenda: '2026-11-18',
          decisionSaysWho: true
        })
      ]),
      AGENDA
    );

    const found = (await screen.findByText('Arbustum')).closest('tr')!;
    expect(within(found).getByRole('link', { name: 'Brian Torphic' }).getAttribute('href')).toBe('/people/bt');
    // a uid the directory has no name for is shown bare, and still linked
    expect(within(found).getByRole('link', { name: 'zulalila' }).getAttribute('href')).toBe('/people/zulalila');
    expect(within(found).getByText(/^Chair changed from/)).toBeTruthy();
    const meeting = within(found).getByRole('link', { name: '2026-11-18' });
    expect(meeting.getAttribute('href')).toBe('https://agenda.example.org/meetings/2026-11-18');
    expect(within(found).queryByText(/names nobody/)).toBeNull();
  });

  it('says a decision that names nobody may not be this change', async () => {
    show(
      answering([
        row('Arbustum', {
          change: 'holder',
          was: 'zulalila',
          now: 'bt',
          decisionTitle: 'Appoint a VP',
          decisionSaysWho: false
        })
      ])
    );

    const found = (await screen.findByText('Arbustum')).closest('tr')!;
    expect(within(found).getByText(/^Holder changed from/)).toBeTruthy();
    expect(within(found).getByText('It names nobody, so check it is this change.')).toBeTruthy();
  });

  it('tells a decision not found from one not looked for', async () => {
    show(answering([row('Boyau'), row('Cheverel', { checked: false })]));

    const none = (await screen.findByText('Boyau')).closest('tr')!;
    expect(within(none).getByText('No resolution found')).toBeTruthy();
    expect(within(none).getByText('no longer listed as a PMC')).toBeTruthy();
    const unchecked = screen.getByText('Cheverel').closest('tr')!;
    expect(within(unchecked).getByText('Not checked')).toBeTruthy();
    expect(within(unchecked).queryByText('No resolution found')).toBeNull();
  });

  it('shows the meeting unlinked where BAT is not known', async () => {
    show(
      answering([
        row('Arbustum', { decisionTitle: 'Terminate the Apache Arbustum Project', decisionAgenda: '2026-11-18' })
      ])
    );

    const found = (await screen.findByText('Arbustum')).closest('tr')!;
    expect(within(found).getByText(/2026-11-18/)).toBeTruthy();
    expect(within(found).queryByRole('link')).toBeNull();
  });

  it('says what fills an empty page', async () => {
    show(answering([]));

    expect(await screen.findByText('No edits to check')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
  });

  it('says why it could not read the rows, and reads them again on Retry', async () => {
    const api = answering(
      new Response('403 Forbidden: Only users with role secretary or admin can read', { status: 403 })
    );
    show(api);

    expect(await screen.findByText(/Could not read what the roster read back: Only users with role/)).toBeTruthy();
    api.readbacks.mockResolvedValueOnce(json([row('Boyau')]));
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Boyau')).toBeTruthy();
    expect(screen.queryByText(/Could not read/)).toBeNull();
  });

  it('keeps the rows of the newest reading when an older refusal is said last', async () => {
    const api = answering(new Response('503 Service Unavailable: first', { status: 503 }));
    show(api);
    await screen.findByText(/Could not read what the roster read back: first/);

    // the second reading is refused, and what the server says arrives only after a third reading answered
    let body: ReadableStreamDefaultController<Uint8Array> | undefined;
    const slow = new Response(new ReadableStream<Uint8Array>({ start: (controller) => void (body = controller) }), {
      status: 503
    });
    const say = (text: string) => {
      body?.enqueue(new TextEncoder().encode(text));
      body?.close();
    };
    api.readbacks.mockResolvedValueOnce(slow);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    api.readbacks.mockResolvedValueOnce(json([row('Boyau')]));
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('Boyau')).toBeTruthy();

    say('503 Service Unavailable: stale');
    await new Promise((done) => setTimeout(done, 0));
    expect(screen.queryByText(/Could not read/)).toBeNull();
    expect(screen.getByText('Boyau')).toBeTruthy();
  });

  it('says a seat nobody held, or held vacant, in words and links neither', async () => {
    show(
      answering([
        row('Arbustum', { change: 'chair', was: 'notinavail', now: 'bt', summary: 'chair notinavail to bt' }),
        row('Boyau', { change: 'chair', was: null, now: 'bt', summary: 'chair none to bt' })
      ])
    );

    const vacant = (await screen.findByText('Arbustum')).closest('tr')!;
    expect(within(vacant).getByText(/changed from vacant to/)).toBeTruthy();
    const nobody = screen.getByText('Boyau').closest('tr')!;
    expect(within(nobody).getByText(/changed from nobody to/)).toBeTruthy();
    for (const changed of [vacant, nobody]) {
      expect(
        within(changed)
          .getAllByRole('link')
          .map((link) => link.getAttribute('href'))
      ).toEqual(['/people/bt']);
    }
  });
});
