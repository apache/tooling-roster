import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';

import RosterPerson from '@/js/components/roster/RosterPerson.svelte';
import type { Memberships, PersonApi } from '@/js/libs/roster-person';

// The roster's page of one person. What the roster records of them is the server's
// (tests/roster/test_roster_people.py); what is asked here is that the page says it by the name it is given,
// links each body to its page, says so where there is nothing, and says where the directory shows the groups.

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status });

const jorn: Memberships = {
  uid: 'jorn',
  director: { joined: '2025-03-25' },
  offices: [{ id: 'president', name: 'President', kind: 'executive-office' }],
  pmcs: [
    { id: 'arbustum', name: 'Arbustum', kind: 'pmc', joined: '2001-01-01', chair: true },
    { id: 'boyau', name: 'Boyau', kind: 'pmc', joined: 'before-tracking', chair: false }
  ],
  committees: [
    { id: 'w3crelations', name: 'W3C Relations', kind: 'additional-office', joined: '2025-01-02', chair: false }
  ],
  committers: [{ id: 'carrack', name: 'Carrack', kind: 'pmc', joined: null }]
};

const answering = (memberships: Memberships | Response) => {
  const api = {
    memberships: vi.fn(async () => (memberships instanceof Response ? memberships : json(memberships)))
  } satisfies PersonApi;
  return api;
};

const pages = { arbustum: '/bodies/arbustum', president: '/bodies/president', board: '/bodies/board' };

const show = (api: PersonApi, name: string | undefined = 'Jessica Orn') =>
  render(RosterPerson, { uid: 'jorn', name, pages, api });

afterEach(() => vi.restoreAllMocks());

describe("the roster's page of a person", () => {
  it('says what they are on in a sentence, by the name the page has for them', async () => {
    show(answering(jorn));

    expect(
      await screen.findByText(/^Jessica Orn is a director, holds an office, is on 2 PMCs, chairs 1 of them/)
    ).toBeTruthy();
  });

  it('lists each body, linked to its page, and only the PMC they chair as chaired', async () => {
    show(answering(jorn));

    const offices = await screen.findByRole('region', { name: 'Board and offices' });
    expect(within(offices).getByRole('link', { name: 'Board of Directors' }).getAttribute('href')).toBe(
      '/bodies/board'
    );
    expect(within(offices).getByRole('link', { name: 'President' }).getAttribute('href')).toBe('/bodies/president');
    const pmcs = screen.getByRole('region', { name: 'PMCs' });
    const arbustum = within(pmcs).getByRole('link', { name: 'Arbustum' }).closest('tr')!;
    expect(within(arbustum).getByText('Chair')).toBeTruthy();
    expect(within(arbustum).getByText('2001-01-01')).toBeTruthy();
    const boyau = within(pmcs).getByText('Boyau').closest('tr')!;
    expect(within(boyau).queryByText('Chair')).toBeNull();
    expect(within(boyau).queryByRole('link')).toBeNull();
    expect(within(boyau).getByText('—')).toBeTruthy();
    const committees = screen.getByRole('region', { name: 'Committees' });
    expect(within(committees).getByText(/Advisory committee of/).textContent).toContain('W3C Relations');
    expect(within(screen.getByRole('region', { name: 'Committer on' })).getByText('Carrack')).toBeTruthy();
  });

  it('says so where the roster records them on nothing, and draws no tables', async () => {
    show(answering({ uid: 'jorn', director: null, offices: [], pmcs: [], committees: [], committers: [] }));

    expect(await screen.findByText('Jessica Orn is on nothing the roster records now')).toBeTruthy();
    expect(screen.queryByRole('region', { name: 'PMCs' })).toBeNull();
    expect(screen.queryByRole('table')).toBeNull();
  });

  it('says them by uid where the page has no name for them', async () => {
    render(RosterPerson, { uid: 'jorn', pages, api: answering(jorn) });

    expect(await screen.findByText(/^jorn is a director/)).toBeTruthy();
  });

  it('names the person by the name it has when a Retry fails by an exception, as when it is refused', async () => {
    const api = answering(jorn);
    api.memberships
      .mockResolvedValueOnce(new Response('503 Service Unavailable: committee-info cannot be read', { status: 503 }))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'));
    show(api);
    await screen.findByText(/^Could not read what the roster records of Jessica Orn: committee-info/);

    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(
      await screen.findByText('Could not read what the roster records of Jessica Orn: TypeError: Failed to fetch')
    ).toBeTruthy();
  });

  it('does not draw a refusal that arrives after a newer read has been drawn', async () => {
    const api = answering(jorn);
    let release: (text: string) => void = () => {};
    // a refusal whose body is still arriving when the next read answers
    const slow = new Response(null, { status: 503, statusText: 'Service Unavailable' });
    Object.defineProperty(slow, 'text', { value: () => new Promise<string>((resolve) => (release = resolve)) });
    api.memberships
      .mockResolvedValueOnce(new Response('503 Service Unavailable: busy', { status: 503 }))
      .mockResolvedValueOnce(slow)
      .mockResolvedValueOnce(json(jorn));
    show(api);
    const retry = await screen.findByRole('button', { name: 'Retry' });
    const user = userEvent.setup();
    await user.click(retry);
    await waitFor(() => expect(api.memberships).toHaveBeenCalledTimes(2));
    await user.click(retry);
    expect(await screen.findByText(/^Jessica Orn is a director/)).toBeTruthy();

    const shown: string[] = [];
    const watching = new MutationObserver(() => shown.push(document.body.textContent ?? ''));
    watching.observe(document.body, { subtree: true, childList: true, characterData: true });
    release('503 Service Unavailable: stale');
    // a turn for the stale refusal to be read and, were it taken, drawn
    await new Promise((turn) => setTimeout(turn, 0));
    watching.disconnect();

    expect(shown.some((text) => text.includes('stale'))).toBe(false);
    expect(screen.queryByText(/Could not read/)).toBeNull();
  });

  it('draws a Role column only where a row is chaired', async () => {
    show(
      answering({
        ...jorn,
        pmcs: [{ id: 'boyau', name: 'Boyau', kind: 'pmc', joined: null, chair: false }],
        committees: [{ id: 'concom', name: 'Conferences', kind: 'presidents-committee', joined: null, chair: true }]
      })
    );

    const pmcs = await screen.findByRole('region', { name: 'PMCs' });
    expect(within(pmcs).queryByRole('columnheader', { name: 'Role' })).toBeNull();
    const committees = screen.getByRole('region', { name: 'Committees' });
    expect(within(committees).getByRole('columnheader', { name: 'Role' })).toBeTruthy();
  });

  it('says what failed when the roster cannot be read, and reads it again on Retry', async () => {
    const api = answering(jorn);
    api.memberships.mockResolvedValueOnce(
      new Response('503 Service Unavailable: committee-info cannot be read', { status: 503 })
    );
    show(api);

    expect(
      await screen.findByText('Could not read what the roster records of Jessica Orn: committee-info cannot be read')
    ).toBeTruthy();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    await waitFor(() => expect(screen.queryByText(/Could not read/)).toBeNull());
    expect(screen.getByText(/^Jessica Orn is a director/)).toBeTruthy();
  });

  it('draws only the newest read: an answer a second Retry overtook is never shown', async () => {
    const api = answering(jorn);
    const held: ((r: Response) => void)[] = [];
    const hold = () => new Promise<Response>((resolve) => held.push(resolve));
    api.memberships
      .mockResolvedValueOnce(new Response('busy', { status: 503 }))
      .mockImplementationOnce(hold)
      .mockImplementationOnce(hold);
    show(api);
    const retry = await screen.findByRole('button', { name: 'Retry' });
    const user = userEvent.setup();
    await user.click(retry);
    await user.click(retry);
    await waitFor(() => expect(held).toHaveLength(2));

    // everything the page shows from here on, so that a stale answer drawn and then replaced is still seen
    const shown: string[] = [];
    const watching = new MutationObserver(() => shown.push(document.body.textContent ?? ''));
    watching.observe(document.body, { subtree: true, childList: true, characterData: true });
    held[0]!(json(jorn));
    // a turn of the event loop for the overtaken answer to be read and, were it taken, drawn: the newer
    // one released after it is what the test then waits for, so this bounds nothing it asserts
    await new Promise((turn) => setTimeout(turn, 0));
    held[1]!(json({ uid: 'jorn', director: null, offices: [], pmcs: [], committees: [], committers: [] }));

    expect(await screen.findByText('Jessica Orn is on nothing the roster records now')).toBeTruthy();
    watching.disconnect();
    expect(shown.some((text) => text.includes('is a director'))).toBe(false);
  });
});

describe('the LDAP groups', () => {
  it("link to the directory's page of the person, which shows them", async () => {
    const api = answering(jorn);
    render(RosterPerson, { uid: 'jorn', pages, api, directoryPeople: 'https://directory.example.org/people/' });

    const ldap = await screen.findByRole('region', { name: 'In LDAP' });
    const link = within(ldap).getByRole('link', { name: 'jorn in the directory' });
    expect([link.getAttribute('href'), link.getAttribute('rel')]).toEqual([
      'https://directory.example.org/people/jorn',
      'noopener'
    ]);
  });

  it("are said to be on the directory's page without a link where the roster does not know its address", async () => {
    const api = answering(jorn);
    render(RosterPerson, { uid: 'jorn', pages, api });

    const ldap = await screen.findByRole('region', { name: 'In LDAP' });
    expect(within(ldap).getByText(/shows the account's groups on its own page of the person/)).toBeTruthy();
    expect(within(ldap).queryByRole('link')).toBeNull();
  });
});
