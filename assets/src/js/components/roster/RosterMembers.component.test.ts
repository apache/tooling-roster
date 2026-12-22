import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/svelte';
import userEvent from '@testing-library/user-event';

import RosterMembers from '@/js/components/roster/RosterMembers.svelte';
import { settled, slowAnswer } from '@/js/components/roster/slow-answer';
import {
  ROSTER_CHANGED,
  rosterChanged,
  type MemberList,
  type Membership,
  type RosterApi,
  type RosterBody,
  type RosterMay
} from '@/js/libs/roster-record';

// One of a body's lists as the roster records it. Who may change what, and what a change does to the
// record, are the server's (tests/roster/test_roster_service.py); what is asked here is that the list shows
// what the roster holds - after a change, after a refusal, after a read that failed - and offers only
// what the roster says the reader may do.

const NAMES: Record<string, string> = { bt: 'Brian Torphic', jorn: 'Jessica Orn', jdoe: 'Jane Doe' };

const may = (overrides: Partial<RosterMay> = {}): RosterMay => ({
  uid: 'bt',
  of_record: false,
  committers: { add: true, remove: 'any' },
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

/** A roster holding one body's lists, which an add or a remove changes, or refuses to. */
const holding = (
  lists: { pmc?: Membership[]; committers?: Membership[] },
  { allowed = may(), refuse }: { allowed?: RosterMay; refuse?: { status: number; text: string } } = {}
) => {
  const held: RosterBody = { id: 'arbustum', kind: 'pmc', name: 'Arbustum', chair: 'bt', ...lists };
  const api = {
    body: vi.fn(async () => json(held)),
    may: vi.fn(async () => json(allowed)),
    named: vi.fn(async (uids: string[]) =>
      json(
        uids
          .filter((uid) => uid in NAMES)
          .map((uid) => ({ uid, name: NAMES[uid], standing: uid === 'jorn' ? 'Member' : null }))
      )
    ),
    add: vi.fn(async (_id: string, list: MemberList, uid: string, joined: string) => {
      if (refuse !== undefined) return new Response(refuse.text, { status: refuse.status });
      held[list] = [...(held[list] ?? []), { uid, joined }];
      return json(held);
    }),
    remove: vi.fn(async (_id: string, list: MemberList, uid: string, left: string, pmcToo?: boolean) => {
      for (const each of pmcToo === true ? [list, 'pmc' as const] : [list]) {
        held[each] = (held[each] ?? []).map((m) => (m.uid === uid ? { ...m, left } : m));
      }
      return json(held);
    }),
    fetchUsers: vi.fn(async () => json({ data: [{ uid: 'jdoe', firstname: 'Jane', publicName: 'Jane Doe' }] }))
  } satisfies RosterApi;
  return api;
};

const show = (api: RosterApi, list: MemberList = 'committers') =>
  render(RosterMembers, { recordId: 'arbustum', bodyName: 'Arbustum', list, api });

afterEach(() => vi.restoreAllMocks());

describe("a body's list, as the roster records it", () => {
  it('lists each person by the name BAT shows, with their uid and the day they joined', async () => {
    show(holding({ committers: [{ uid: 'jorn', joined: '2024-02-01' }, { uid: 'nobody' }] }));

    const row = (await screen.findByText('Jessica Orn')).closest('tr')!;
    expect(within(row).getByText('jorn')).toBeTruthy();
    expect(within(row).getByText('2024-02-01')).toBeTruthy();
    // the person block names them, and links to the roster's page of them
    expect(
      within(row)
        .getByRole('link', { name: /Jessica Orn/ })
        .getAttribute('href')
    ).toBe('/people/jorn');
    // a uid with no name BAT knows is shown as the uid, which still says who it is
    expect(screen.getAllByText('nobody').length).toBeGreaterThan(0);
  });

  it('leaves out who has left, and says so where nobody is left', async () => {
    show(holding({ committers: [{ uid: 'jorn', joined: '2024-02-01', left: '2025-01-01' }] }));

    expect(await screen.findByText('No committers recorded')).toBeTruthy();
    expect(screen.queryByText('Jessica Orn')).toBeNull();
  });

  it('offers nothing to a reader the roster lets change nothing', async () => {
    show(
      holding(
        { committers: [{ uid: 'jorn' }] },
        { allowed: may({ uid: 'jorn', committers: { add: false, remove: null } }) }
      )
    );

    await screen.findByText('Jessica Orn');
    expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add committer' })).toBeNull();
  });

  it('tells a reader who may not add a committer that anybody on the PMC may', async () => {
    const nobody = { allowed: may({ uid: 'jorn', committers: { add: false, remove: null } }) };
    const { unmount } = show(holding({ committers: [] }, nobody));
    expect(await screen.findByText('Anybody on the PMC adds them.')).toBeTruthy();
    unmount();

    // a body the roster tracks no committers for yet
    show(holding({}, nobody));
    expect(await screen.findByText('Anybody on the PMC starts the list.')).toBeTruthy();
  });

  it('says what failed when the first read does, and shows the list once a retry reads it', async () => {
    const api = holding({ committers: [{ uid: 'jorn' }] });
    api.body.mockResolvedValueOnce(
      new Response('503 Service Unavailable: the roster is being seeded', { status: 503 })
    );
    show(api);

    expect(await screen.findByText('Could not read the roster of Arbustum: the roster is being seeded')).toBeTruthy();
    await userEvent.setup().click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('Jessica Orn')).toBeTruthy();
    expect(screen.queryByText(/Could not read/)).toBeNull();
  });
});

describe('adding somebody', () => {
  it('adds the person the search offered, and shows the list as the roster then holds it', async () => {
    const api = holding({ committers: [{ uid: 'jorn' }] });
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Add a committer'), 'jane');
    await user.click(await screen.findByRole('button', { name: /Jane Doe/ }));
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(await screen.findByText('Committer added: Jane Doe.')).toBeTruthy();
    expect(api.add).toHaveBeenCalledWith(
      'arbustum',
      'committers',
      'jdoe',
      expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/),
      ''
    );
    const row = screen.getByText('jdoe').closest('tr')!;
    expect(within(row).getByText('Jane Doe')).toBeTruthy();
  });

  it('sends the vote with a committer, and clears it for the next', async () => {
    const api = holding({ committers: [] });
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Add a committer'), 'jane');
    await user.click(await screen.findByRole('button', { name: /Jane Doe/ }));
    await user.type(screen.getByLabelText('Vote'), 'https://lists.apache.org/thread/abc');
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(await screen.findByText('Committer added: Jane Doe.')).toBeTruthy();
    expect(api.add).toHaveBeenCalledWith(
      'arbustum',
      'committers',
      'jdoe',
      expect.any(String),
      'https://lists.apache.org/thread/abc'
    );
    expect((screen.getByLabelText('Vote') as HTMLInputElement).value).toBe('');
  });

  it('links the vote field to the last 30 days of VOTE threads on the private list the roster names', async () => {
    show(holding({ committers: [] }, { allowed: may({ private_list: 'private@arbustum.apache.org' }) }));

    await screen.findByLabelText('Vote');
    const archive = screen.getByRole('link', { name: /VOTE threads of the last 30 days/ });
    expect(archive.getAttribute('href')).toBe(
      'https://lists.apache.org/list?private@arbustum.apache.org:lte=30d:&header_subject=VOTE'
    );
    expect(archive.textContent).toContain('private@arbustum.apache.org');
    expect([archive.getAttribute('target'), archive.getAttribute('rel')]).toEqual(['_blank', 'noopener noreferrer']);
  });

  it('offers no archive where the roster knows no private list', async () => {
    show(holding({ committers: [] }));

    await screen.findByLabelText('Vote');
    expect(screen.queryByRole('link', { name: /VOTE threads/ })).toBeNull();
  });

  it('asks for no vote on the PMC list', async () => {
    show(
      holding({ pmc: [] }, { allowed: may({ uid: 'dle', of_record: true, pmc: { add: true, remove: 'any' } }) }),
      'pmc'
    );

    await screen.findByLabelText('Add a PMC member');
    expect(screen.queryByLabelText('Vote')).toBeNull();
  });

  it('says who is missing rather than sending a name nobody chose', async () => {
    const api = holding({ committers: [] });
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Add a committer'), 'jane');
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(await screen.findByText('Choose who to add from the names the search offers.')).toBeTruthy();
    expect(api.add).not.toHaveBeenCalled();
  });

  it("says why the roster refused, in the roster's words", async () => {
    const api = holding(
      { committers: [] },
      { refuse: { status: 400, text: "400 Bad Request: '2031-01-01' is not a day that has happened yet" } }
    );
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Add a committer'), 'jane');
    await user.click(await screen.findByRole('button', { name: /Jane Doe/ }));
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(
      await screen.findByText("Could not add Jane Doe: '2031-01-01' is not a day that has happened yet")
    ).toBeTruthy();
    expect(screen.getByText('No committers recorded')).toBeTruthy();
  });

  it('offers what the newest search found, whatever order the answers arrive in', async () => {
    const api = holding({ committers: [] });
    let releaseFirst: () => void = () => undefined;
    api.fetchUsers
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            releaseFirst = () =>
              resolve(json({ data: [{ uid: 'jorn', firstname: 'Jessica', publicName: 'Jessica Orn' }] }));
          })
      )
      .mockImplementationOnce(async () => json({ data: [{ uid: 'jdoe', firstname: 'Jane', publicName: 'Jane Doe' }] }));
    show(api);
    const user = userEvent.setup();
    const field = await screen.findByLabelText('Add a committer');

    await user.type(field, 'ja');
    await user.type(field, 'n');
    await screen.findByRole('button', { name: /Jane Doe/ });
    releaseFirst();
    // asked after the late answer was released, and touching nothing it could have touched: by the
    // time this is drawn, the late answer has done whatever it does
    await user.click(screen.getByRole('button', { name: 'Add committer' }));
    await screen.findByText('Choose who to add from the names the search offers.');

    expect(screen.queryByRole('button', { name: /Jessica Orn/ })).toBeNull();
    expect(screen.getByRole('button', { name: /Jane Doe/ })).toBeTruthy();
  });
});

describe('taking somebody off', () => {
  it('asks first, names who goes, and shows the list as the roster then holds it', async () => {
    const api = holding({ committers: [{ uid: 'jorn' }, { uid: 'jdoe' }] });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Remove Jessica Orn from the committers of Arbustum' }));
    await user.click(await screen.findByRole('button', { name: 'Remove Jessica Orn' }));

    expect(await screen.findByText('Committer removed: Jessica Orn.')).toBeTruthy();
    expect(api.remove).toHaveBeenCalledWith('arbustum', 'committers', 'jorn', expect.stringMatching(/^\d{4}-/));
    await waitFor(() => expect(screen.queryByRole('link', { name: /Jessica Orn/ })).toBeNull());
    expect(screen.getByText('Jane Doe')).toBeTruthy();
  });

  it('tells the rest of the page the roster changed, after an add and after a removal', async () => {
    // the history on the same page reads the body again on it (RosterHistory.component.test.ts)
    const said: string[] = [];
    const listener = (event: Event) => said.push((event as CustomEvent<string>).detail);
    window.addEventListener(ROSTER_CHANGED, listener);
    try {
      const api = holding({ committers: [{ uid: 'jorn' }] });
      show(api);
      const user = userEvent.setup();

      await user.type(await screen.findByLabelText('Add a committer'), 'jane');
      await user.click(await screen.findByRole('button', { name: /Jane Doe/ }));
      await user.click(screen.getByRole('button', { name: 'Add committer' }));
      await screen.findByText('Committer added: Jane Doe.');
      await user.click(
        await screen.findByRole('button', { name: 'Remove Jessica Orn from the committers of Arbustum' })
      );
      await user.click(await screen.findByRole('button', { name: 'Remove Jessica Orn' }));
      await screen.findByText('Committer removed: Jessica Orn.');

      expect(said).toEqual(['arbustum', 'arbustum']);
    } finally {
      window.removeEventListener(ROSTER_CHANGED, listener);
    }
  });

  it('offers a member who may only go themselves the one change that is theirs', async () => {
    show(
      holding(
        { pmc: [{ uid: 'bt' }, { uid: 'jorn' }] },
        { allowed: may({ uid: 'jorn', of_record: true, pmc: { add: false, remove: 'self' } }) }
      ),
      'pmc'
    );

    expect(await screen.findByRole('button', { name: 'Leave the PMC of Arbustum' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Remove Brian Torphic/ })).toBeNull();
  });

  it('asks a member leaving the PMC nothing about the PMC: the choice belongs to the committers card', async () => {
    show(
      holding(
        { pmc: [{ uid: 'bt' }, { uid: 'jorn' }], committers: [{ uid: 'jorn' }] },
        {
          allowed: may({
            uid: 'jorn',
            of_record: true,
            committers: { add: true, remove: 'self' },
            pmc: { add: false, remove: 'self' }
          })
        }
      ),
      'pmc'
    );
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Leave the PMC of Arbustum' }));
    const dialog = await screen.findByRole('dialog');

    expect(within(dialog).getByText(/You leave the PMC of Arbustum\./)).toBeTruthy();
    expect(within(dialog).queryByRole('radio')).toBeNull();
    expect(within(dialog).queryByText(/access/)).toBeNull();
  });
});

describe('a committer leaving', () => {
  const DAY = expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/);

  /** jorn, a committer of Arbustum - and on its PMC too, where `onThePmc` - as the roster answers them. */
  const leaving = ({ onThePmc = false, ofRecord = true }: { onThePmc?: boolean; ofRecord?: boolean } = {}) =>
    holding(
      { pmc: [{ uid: 'bt' }, ...(onThePmc ? [{ uid: 'jorn' }] : [])], committers: [{ uid: 'jorn' }, { uid: 'jdoe' }] },
      {
        allowed: may({
          uid: 'jorn',
          of_record: ofRecord,
          committers: { add: onThePmc, remove: 'self' },
          pmc: { add: false, remove: ofRecord && onThePmc ? 'self' : null }
        })
      }
    );

  const openLeave = async (user: ReturnType<typeof userEvent.setup>) => {
    const button = await screen.findByRole('button', { name: 'Leave the committers of Arbustum' });
    expect(button.textContent?.trim()).toBe('Leave the committers');
    await user.click(button);
    return screen.findByRole('dialog');
  };

  it('offers a committer the leave on their own row, and takes nobody else off', async () => {
    const api = leaving();
    show(api);
    const user = userEvent.setup();

    const dialog = await openLeave(user);
    expect(screen.queryByRole('button', { name: /Remove Jane Doe/ })).toBeNull();
    expect(within(dialog).getByText(/You leave the committers of Arbustum\./)).toBeTruthy();
    // not on the PMC, so there is nothing to choose, and the project's group is theirs no longer
    expect(within(dialog).queryByRole('radio')).toBeNull();
    expect(within(dialog).getByText(/Your access to Arbustum ends\./)).toBeTruthy();
    await user.click(within(dialog).getByRole('button', { name: 'Leave the committers of Arbustum' }));

    expect(await screen.findByText('You left the committers of Arbustum.')).toBeTruthy();
    expect(api.remove).toHaveBeenCalledExactlyOnceWith('arbustum', 'committers', 'jorn', DAY);
  });

  it('lets a PMC member stay on the PMC, which is what it starts at, and sends the leave alone', async () => {
    const api = leaving({ onThePmc: true });
    show(api);
    const user = userEvent.setup();

    const dialog = await openLeave(user);
    const stay = within(dialog).getByRole('radio', { name: 'Stay on the PMC' }) as HTMLInputElement;
    const go = within(dialog).getByRole('radio', { name: 'Leave the PMC too' }) as HTMLInputElement;
    expect([stay.checked, go.checked, go.disabled]).toEqual([true, false, false]);
    // one named group, whose arrow keys move between its two choices
    expect(within(dialog).getByRole('group', { name: 'Your seat on the PMC' })).toBeTruthy();
    expect([stay.name, go.name]).toEqual(['roster-pmc-too', 'roster-pmc-too']);
    // what each does to their access to the project, beside it
    const said = (radio: HTMLElement) =>
      document.getElementById(radio.getAttribute('aria-describedby') ?? '')?.textContent?.trim();
    expect([said(stay), said(go)]).toEqual([
      'You keep your access to Arbustum, as a member of its PMC.',
      'Your access to Arbustum ends.'
    ]);
    expect(within(dialog).queryByText(/You leave the committers of Arbustum\. .*Your access/)).toBeNull();
    await user.click(within(dialog).getByRole('button', { name: 'Leave the committers of Arbustum' }));

    expect(await screen.findByText('You left the committers of Arbustum.')).toBeTruthy();
    expect(api.remove).toHaveBeenCalledExactlyOnceWith('arbustum', 'committers', 'jorn', DAY);
  });

  it('lets a PMC member leave the PMC too, in the one request', async () => {
    const api = leaving({ onThePmc: true });
    show(api);
    const user = userEvent.setup();

    const dialog = await openLeave(user);
    await user.click(within(dialog).getByRole('radio', { name: 'Leave the PMC too' }));
    expect(within(dialog).getByText(/You leave the committers and the PMC of Arbustum\./)).toBeTruthy();
    await user.click(within(dialog).getByRole('button', { name: 'Leave the committers and the PMC of Arbustum' }));

    expect(await screen.findByText('You left the committers and the PMC of Arbustum.')).toBeTruthy();
    expect(api.remove).toHaveBeenCalledExactlyOnceWith('arbustum', 'committers', 'jorn', DAY, true);
  });

  it('says why the PMC is not left with it before the roster is of record, and leaves the committers', async () => {
    const api = leaving({ onThePmc: true, ofRecord: false });
    show(api);
    const user = userEvent.setup();

    const dialog = await openLeave(user);
    const go = within(dialog).getByRole('radio', { name: 'Leave the PMC too' }) as HTMLInputElement;
    expect(go.disabled).toBe(true);
    const why = document.getElementById(go.getAttribute('aria-describedby') ?? '');
    expect(why?.textContent?.trim()).toBe(
      'The PMC itself is changed in committee-info.txt until the roster is of record.'
    );
    await user.click(within(dialog).getByRole('button', { name: 'Leave the committers of Arbustum' }));

    expect(await screen.findByText('You left the committers of Arbustum.')).toBeTruthy();
    expect(api.remove).toHaveBeenCalledExactlyOnceWith('arbustum', 'committers', 'jorn', DAY);
  });

  it('tells the chair to resign the chair before leaving the PMC', async () => {
    show(
      holding(
        { pmc: [{ uid: 'bt' }], committers: [{ uid: 'bt' }, { uid: 'jorn' }] },
        { allowed: may({ uid: 'bt', of_record: true, committers: { add: true, remove: 'any' } }) }
      )
    );
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Leave the committers of Arbustum' }));
    const dialog = await screen.findByRole('dialog');
    const go = within(dialog).getByRole('radio', { name: 'Leave the PMC too' }) as HTMLInputElement;

    expect(go.disabled).toBe(true);
    expect(document.getElementById(go.getAttribute('aria-describedby') ?? '')?.textContent?.trim()).toBe(
      'You chair the PMC of Arbustum: resign the chair first, then leave the PMC.'
    );
    // the chair goes on taking anybody else off
    expect(screen.getByRole('button', { name: 'Remove Jessica Orn from the committers of Arbustum' })).toBeTruthy();
  });
});

describe('a date emptied, and the name kept', () => {
  it('asks for the day somebody joined where the field was emptied, and sends nothing', async () => {
    const api = holding({ committers: [] });
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Add a committer'), 'jane');
    await user.click(await screen.findByRole('button', { name: /Jane Doe/ }));
    await user.clear(screen.getByLabelText('Joined'));
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(await screen.findByText('Give the day they joined.')).toBeTruthy();
    expect(api.add).not.toHaveBeenCalled();
  });

  it('asks for the day somebody left where the field was emptied, and sends nothing', async () => {
    const api = holding({ committers: [{ uid: 'jorn' }] });
    show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Remove Jessica Orn from the committers of Arbustum' }));
    await user.clear(await screen.findByLabelText('Left'));
    await user.click(screen.getByRole('button', { name: 'Remove Jessica Orn' }));

    expect(await screen.findByText('Give the day they left.')).toBeTruthy();
    expect(api.remove).not.toHaveBeenCalled();
  });
});

/** Every text the element showed, as it changed: for what a page drew in between, not how it ended. */
const watch = (element: HTMLElement) => {
  const shown: string[] = [];
  new MutationObserver(() => shown.push(element.textContent ?? '')).observe(element, {
    subtree: true,
    childList: true,
    characterData: true
  });
  return shown;
};

describe('the PMC, once the roster is of record', () => {
  it('names its chair, and offers the Secretary no Remove on the chair, whom the roster keeps', async () => {
    show(
      holding(
        { pmc: [{ uid: 'bt' }, { uid: 'jorn', joined: '2024-02-01' }] },
        { allowed: may({ uid: 'dle', of_record: true, pmc: { add: true, remove: 'any' } }) }
      ),
      'pmc'
    );

    const chair = (await screen.findByText('Brian Torphic')).closest('tr')!;
    expect(within(chair).getByText('Chair')).toBeTruthy();
    expect(within(chair).queryByRole('button', { name: /Remove/ })).toBeNull();
    const member = screen.getByText('Jessica Orn').closest('tr')!;
    expect(within(member).getByText('Member')).toBeTruthy();
    expect(within(member).getByRole('button', { name: 'Remove Jessica Orn from the PMC of Arbustum' })).toBeTruthy();
  });
});

describe("an office's advisory committee", () => {
  const office = (lists: { pmc?: Membership[] }, allowed: RosterMay) => {
    const api = holding(lists, { allowed });
    api.body.mockImplementation(async () =>
      json({ id: 'treasurer', kind: 'executive-office', name: 'Treasurer', holder: 'kurt', ...lists })
    );
    render(RosterMembers, {
      recordId: 'treasurer',
      bodyName: 'Treasurer',
      list: 'pmc',
      committee: 'advisory committee',
      api
    });
    return api;
  };

  it('calls it an advisory committee, and says the Secretary adds to it', async () => {
    // the record leaves out an office's advisory committee while nobody is on it
    office({}, may({ uid: 'jorn', of_record: true }));

    expect(await screen.findByText('No advisory committee members recorded')).toBeTruthy();
    expect(screen.getByText('The officer or the Secretary adds them.')).toBeTruthy();
  });

  it('has no chair, so no Role, and offers the Secretary to add and a member to leave it', async () => {
    office({ pmc: [{ uid: 'jorn' }] }, may({ uid: 'dle', of_record: true, pmc: { add: true, remove: 'any' } }));

    await screen.findByText('Jessica Orn');
    expect(screen.queryByRole('columnheader', { name: 'Role' })).toBeNull();
    expect(screen.getByLabelText('Add an advisory committee member')).toBeTruthy();
    expect(
      screen.getByRole('button', { name: 'Remove Jessica Orn from the advisory committee of Treasurer' })
    ).toBeTruthy();
  });

  it('offers a member to leave the advisory committee, by its name', async () => {
    office({ pmc: [{ uid: 'jorn' }] }, may({ uid: 'jorn', of_record: true, pmc: { add: false, remove: 'self' } }));

    expect(await screen.findByRole('button', { name: 'Leave the advisory committee of Treasurer' })).toBeTruthy();
  });
});

describe("a board or President's committee", () => {
  const board = (lists: { pmc?: Membership[] }, allowed: RosterMay, chaired: { chair?: string } = { chair: 'bt' }) => {
    const api = holding(lists, { allowed });
    api.body.mockImplementation(async () =>
      json({ id: 'legal', kind: 'board-committee', name: 'Legal Affairs', ...chaired, ...lists })
    );
    render(RosterMembers, { recordId: 'legal', bodyName: 'Legal Affairs', list: 'pmc', committee: 'committee', api });
    return api;
  };

  it('calls its list members, and says the Secretary adds them, not its chair', async () => {
    board({}, may({ uid: 'bt', of_record: true }), {});

    expect(await screen.findByText('No committee members recorded')).toBeTruthy();
    expect(screen.getByText('The Secretary adds them.')).toBeTruthy();
  });

  it('lists its chair, whom the record need not hold among its members, and offers no Remove', async () => {
    board({ pmc: [{ uid: 'jorn' }] }, may({ uid: 'dle', of_record: true, pmc: { add: true, remove: 'any' } }));

    const chair = (await screen.findByText('Brian Torphic')).closest('tr')!;
    expect(within(chair).getByText('Chair')).toBeTruthy();
    expect(within(chair).queryByRole('button', { name: /Remove/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Remove Jessica Orn from Legal Affairs' })).toBeTruthy();
  });

  it('names its chair, and offers the Secretary to add and to remove anybody but the chair', async () => {
    board(
      { pmc: [{ uid: 'bt' }, { uid: 'jorn', joined: '2024-02-01' }] },
      may({ uid: 'dle', of_record: true, pmc: { add: true, remove: 'any' } })
    );

    const chair = (await screen.findByText('Brian Torphic')).closest('tr')!;
    expect(within(chair).getByText('Chair')).toBeTruthy();
    expect(within(chair).queryByRole('button', { name: /Remove/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Remove Jessica Orn from Legal Affairs' })).toBeTruthy();
    expect(screen.getByLabelText('Add a committee member')).toBeTruthy();
  });

  it('offers a member to leave the committee, by its name', async () => {
    board(
      { pmc: [{ uid: 'bt' }, { uid: 'jorn' }] },
      may({ uid: 'jorn', of_record: true, pmc: { add: false, remove: 'self' } })
    );

    const leave = await screen.findByRole('button', { name: 'Leave Legal Affairs' });
    expect(leave.textContent?.trim()).toBe('Leave the committee');
  });
});

describe('what the list does without', () => {
  it('shows the list by uid when the names cannot be had', async () => {
    const api = holding({ committers: [{ uid: 'jorn', joined: '2024-02-01' }] });
    api.named.mockRejectedValue(new TypeError('Failed to fetch'));
    show(api);

    const row = (await screen.findByText('2024-02-01')).closest('tr')!;
    expect(within(row).getAllByText('jorn').length).toBeGreaterThan(0);
    expect(screen.queryByText(/Could not read/)).toBeNull();
  });

  it('shows the list, offers nothing, and says why, when the roster cannot say what may be changed', async () => {
    const api = holding({ committers: [{ uid: 'jorn' }] });
    api.may.mockRejectedValue(new TypeError('Failed to fetch'));
    show(api);

    expect(await screen.findByText('Jessica Orn')).toBeTruthy();
    expect(screen.getByText(/The roster did not say what you may change here/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Remove/ })).toBeNull();
  });

  it('does not offer somebody already on the list', async () => {
    const api = holding({ committers: [{ uid: 'jdoe' }] });
    show(api);
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText('Add a committer'), 'jane');
    await waitFor(() => expect(api.fetchUsers).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(await screen.findByText('Choose who to add from the names the search offers.')).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Jane Doe \(|^Jane Doe jdoe$/ })).toBeNull();
    expect(screen.queryByRole('list', { name: 'People matching the search' })).toBeNull();
  });

  it('never shows a read that a newer one overtook', async () => {
    const api = holding({ committers: [{ uid: 'jdoe' }] });
    let releaseOld: () => void = () => undefined;
    api.body
      .mockResolvedValueOnce(new Response('503 Service Unavailable: busy', { status: 503 }))
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            releaseOld = () =>
              resolve(json({ id: 'arbustum', kind: 'pmc', name: 'Arbustum', committers: [{ uid: 'jorn' }] }));
          })
      );
    const { container } = show(api);
    const user = userEvent.setup();

    await user.click(await screen.findByRole('button', { name: 'Retry' }));
    await user.click(screen.getByRole('button', { name: 'Retry' }));
    await screen.findByText('Jane Doe');
    const shown = watch(container);
    releaseOld();
    // the overtaken answer, released after the newer one was drawn, has done whatever it does by then
    await new Promise((settle) => setTimeout(settle, 50));

    expect(shown.some((text) => text.includes('Jessica Orn'))).toBe(false);
    expect(screen.getByText('Jane Doe')).toBeTruthy();
  });
});

describe('the search, after a choice', () => {
  it('offers nothing the search still out answers once somebody is chosen from what it offered', async () => {
    const api = holding({ committers: [] });
    let releaseNewest: () => void = () => undefined;
    // "ja" answers at once, with Jane Doe; "jan" is still out when she is chosen from that answer
    api.fetchUsers.mockImplementationOnce(async () =>
      json({ data: [{ uid: 'jdoe', firstname: 'Jane', publicName: 'Jane Doe' }] })
    );
    api.fetchUsers.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          releaseNewest = () => resolve(json({ data: [{ uid: 'jtwo', firstname: 'Janet', publicName: 'Janet Two' }] }));
        })
    );
    const { container } = show(api);
    const user = userEvent.setup();
    const field = await screen.findByLabelText('Add a committer');

    await user.type(field, 'ja');
    await screen.findByRole('button', { name: /Jane Doe/ });
    await user.type(field, 'n');
    await user.click(screen.getByRole('button', { name: /Jane Doe/ }));
    const shown = watch(container);
    releaseNewest();
    await user.click(screen.getByRole('button', { name: 'Add committer' }));

    expect(await screen.findByText('Committer added: Jane Doe.')).toBeTruthy();
    expect(shown.some((text) => text.includes('Janet Two'))).toBe(false);
  });
});

describe('a change made elsewhere on the page', () => {
  it('reads the list again when this body changes, and names the chair the roster then has', async () => {
    const api = holding(
      { pmc: [{ uid: 'bt' }, { uid: 'jorn' }] },
      { allowed: may({ uid: 'dle', of_record: true, pmc: { add: true, remove: 'any' } }) }
    );
    show(api, 'pmc');
    const chairRow = (await screen.findByText('Brian Torphic')).closest('tr')!;
    expect(within(chairRow).getByText('Chair')).toBeTruthy();

    api.body.mockResolvedValue(
      json({
        id: 'arbustum',
        kind: 'pmc',
        name: 'Arbustum',
        chair: 'notinavail',
        pmc: [{ uid: 'bt' }, { uid: 'jorn' }]
      })
    );
    rosterChanged('arbustum');

    const row = (await screen.findByRole('button', { name: 'Remove Brian Torphic from the PMC of Arbustum' })).closest(
      'tr'
    )!;
    expect(within(row).queryByText('Chair')).toBeNull();
  });
});

describe('a refusal said after a newer reading answered', () => {
  it('leaves the list the newer reading answered', async () => {
    const api = holding({ committers: [{ uid: 'jorn', joined: '2025-06-20' }] });
    api.body.mockResolvedValueOnce(new Response('503 Service Unavailable: first', { status: 503 }));
    show(api);
    await screen.findByText(/Could not read the roster of Arbustum: first/);

    const slow = slowAnswer(503);
    api.body.mockResolvedValueOnce(slow.response);
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.queryByText(/Could not read/)).toBeNull());

    slow.say('503 Service Unavailable: stale');
    await settled();
    expect(screen.queryByText(/Could not read/)).toBeNull();
    expect(screen.getByText('Jessica Orn')).toBeTruthy();
  });
});
