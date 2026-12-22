import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';

import RosterHistory from '@/js/components/roster/RosterHistory.svelte';
import { settled, slowAnswer } from '@/js/components/roster/slow-answer';
import { rosterChanged, type HistoryApi, type RosterEvent } from '@/js/libs/roster-record';

// A body's history as the roster keeps it. What the roster logs for each change is the server's
// (tests/roster/test_roster_service.py); what is asked here is that each row says on what authority the
// change was made, and that the history follows a change made elsewhere on the page.

const event = (summary: string, source: string, extra: Partial<RosterEvent> = {}): RosterEvent => ({
  at: '2025-06-20T10:00:00+00:00',
  source,
  by: null,
  meeting: null,
  summary,
  vote: null,
  ...extra
});

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const holding = (events: RosterEvent[]) => {
  let held = events;
  const api = {
    events: vi.fn(async () => json(held)),
    named: vi.fn(async () => json([{ uid: 'dle', name: 'Dana Le' }]))
  } satisfies HistoryApi;
  return { api, set: (next: RosterEvent[]) => (held = next) };
};

const show = (api: HistoryApi) =>
  render(RosterHistory, { recordId: 'arbustum', bodyName: 'Arbustum', agendaAt: 'https://agenda.example.org', api });

afterEach(() => vi.restoreAllMocks());

describe("a body's history", () => {
  it('says for each change whether a meeting, a person or the file made it', async () => {
    const { api } = holding([
      event('jorn joined as a committer on 2025-06-20', 'api', { by: 'dle' }),
      event('chair changed to bt: Change the Apache Arbustum Project Chair', 'feed', { meeting: '2025-06-18' }),
      event('read from committee-info.txt and committee-info.yaml', 'seed')
    ]);
    show(api);

    const byPerson = (await screen.findByText('jorn joined as a committer on 2025-06-20')).closest('tr')!;
    // named, and linked to the roster's page of them
    expect(within(byPerson).getByRole('link', { name: 'Dana Le' }).getAttribute('href')).toBe('/people/dle');
    // BAT's page of the meeting, where readers reach BAT, marked as leaving the roster
    const byMeeting = screen.getByText(/chair changed to bt/).closest('tr')!;
    const meeting = within(byMeeting).getByRole('link', { name: '2025-06-18' });
    expect([meeting.getAttribute('href'), meeting.getAttribute('rel')]).toEqual([
      'https://agenda.example.org/meetings/2025-06-18',
      'noopener'
    ]);
    const byFile = screen.getByText('read from committee-info.txt and committee-info.yaml').closest('tr')!;
    expect(within(byFile).getByText('committee-info.txt')).toBeTruthy();
  });

  it('links the vote a committer was added on', async () => {
    const vote = 'https://lists.apache.org/thread/abc';
    show(holding([event('jdoe joined as a committer on 2025-06-20', 'api', { by: 'dle', vote })]).api);

    const row = (await screen.findByText('jdoe joined as a committer on 2025-06-20')).closest('tr')!;
    expect(within(row).getByRole('link', { name: "the PMC's vote" }).getAttribute('href')).toBe(vote);
  });

  it('says what would fill an empty history', async () => {
    show(holding([]).api);

    expect(await screen.findByText('No changes recorded')).toBeTruthy();
  });

  it('says what failed when the first read does, and reads it again on Retry', async () => {
    const { api } = holding([event('read from committee-info.txt and committee-info.yaml', 'seed')]);
    api.events.mockResolvedValueOnce(new Response("404 Not Found: the roster has no body 'arbustum'", { status: 404 }));
    show(api);

    expect(
      await screen.findByText("Could not read the history of Arbustum: the roster has no body 'arbustum'")
    ).toBeTruthy();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('read from committee-info.txt and committee-info.yaml')).toBeTruthy();
  });

  it('reads itself again when the page changes this body, and not for another', async () => {
    const { api, set } = holding([event('read from committee-info.txt and committee-info.yaml', 'seed')]);
    show(api);
    await screen.findByText('read from committee-info.txt and committee-info.yaml');

    set([event('jorn joined as a committer on 2025-06-20', 'api', { by: 'dle' })]);
    rosterChanged('boyau');
    rosterChanged('arbustum');

    expect(await screen.findByText('jorn joined as a committer on 2025-06-20')).toBeTruthy();
    expect(api.events).toHaveBeenCalledTimes(2);
  });

  it('shows the newest fifty, and the rest on asking', async () => {
    const many = Array.from({ length: 60 }, (_, i) => event(`change ${i}`, 'seed'));
    show(holding(many).api);

    await screen.findByText('change 0');
    expect(screen.queryByText('change 55')).toBeNull();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Show all 60 changes' }));

    await waitFor(() => expect(screen.getByText('change 55')).toBeTruthy());
  });
});

describe('reads that overlap', () => {
  it('never shows a read that a newer one overtook', async () => {
    const { api } = holding([event('NEW: jorn joined as a committer on 2025-06-20', 'api', { by: 'dle' })]);
    let releaseOld: () => void = () => undefined;
    api.events.mockImplementationOnce(
      () =>
        new Promise((resolve) => (releaseOld = () => resolve(json([event('OLD: read from committee-info', 'seed')]))))
    );
    const { container } = show(api);

    rosterChanged('arbustum');
    await screen.findByText('NEW: jorn joined as a committer on 2025-06-20');
    const shown: string[] = [];
    new MutationObserver(() => shown.push(container.textContent ?? '')).observe(container, {
      subtree: true,
      childList: true,
      characterData: true
    });
    releaseOld();
    // the overtaken answer, released after the newer one was drawn, has done whatever it does by then
    await new Promise((settle) => setTimeout(settle, 50));

    expect(shown.some((text) => text.includes('OLD'))).toBe(false);
  });

  it('shows the history by uid when the names cannot be had', async () => {
    const { api } = holding([event('jorn joined as a committer on 2025-06-20', 'api', { by: 'dle' })]);
    api.named.mockRejectedValue(new TypeError('Failed to fetch'));
    show(api);

    const row = (await screen.findByText('jorn joined as a committer on 2025-06-20')).closest('tr')!;
    expect(within(row).getByText('dle')).toBeTruthy();
  });

  it('names a board meeting without a link where the page does not know where readers reach BAT', async () => {
    const { api } = holding([
      event('chair changed to bt: Change the Apache Arbustum Project Chair', 'feed', { meeting: '2025-06-18' })
    ]);
    render(RosterHistory, { recordId: 'arbustum', bodyName: 'Arbustum', api });

    const row = (await screen.findByText(/chair changed to bt/)).closest('tr')!;
    expect(within(row).getByText(/2025-06-18/)).toBeTruthy();
    expect(row.querySelector('a')).toBeNull();
  });
});

describe('a refusal said after a newer reading answered', () => {
  it('leaves the history the newer reading answered', async () => {
    const { api } = holding([event('read from committee-info.txt and committee-info.yaml', 'seed')]);
    api.events.mockResolvedValueOnce(new Response('503 Service Unavailable: first', { status: 503 }));
    show(api);
    await screen.findByText(/Could not read the history of Arbustum: first/);

    const slow = slowAnswer(503);
    api.events.mockResolvedValueOnce(slow.response);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('read from committee-info.txt and committee-info.yaml')).toBeTruthy();

    slow.say('503 Service Unavailable: stale');
    await settled();
    expect(screen.queryByText(/Could not read/)).toBeNull();
  });
});
