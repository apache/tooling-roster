import { describe, expect, it, vi } from 'vitest';
import { searchFailure, searchUsers } from '@/js/components/user-search';

const found = (uids: string[]) =>
  new Response(JSON.stringify({ data: uids.map((uid) => ({ uid, publicName: uid })) }), {
    status: 200
  });

describe('searchUsers', () => {
  it('asks the roster once there is enough typed to be worth asking', async () => {
    const fetchUsers = vi.fn(async () => found(['sander']));
    await expect(searchUsers({ fetchUsers }, 'sa')).resolves.toEqual([{ uid: 'sander', publicName: 'sander' }]);
    expect(fetchUsers).toHaveBeenCalledWith('sa');
  });

  it('offers nobody, and asks nothing, for a search too short to narrow anything', async () => {
    const fetchUsers = vi.fn(async () => found(['sander']));
    await expect(searchUsers({ fetchUsers }, 's')).resolves.toEqual([]);
    expect(fetchUsers).not.toHaveBeenCalled();
  });

  it('rejects with what the roster said when it refuses', async () => {
    const fetchUsers = vi.fn(async () => new Response('not authorised', { status: 403 }));
    await expect(searchUsers({ fetchUsers }, 'sander')).rejects.toThrow('not authorised');
  });
});

describe('searchFailure', () => {
  const said = (body: string) => searchFailure('hal(', new Error(body));

  it('says the reason a JSON refusal gives, not the JSON', () => {
    expect(said(JSON.stringify({ error: 'not a valid search pattern' }))).toBe(
      'Could not search for "hal(": not a valid search pattern. Change the search to try again.'
    );
  });

  it('says there was no reason where the body was empty, rather than leaving a blank', () => {
    expect(said('')).toBe('Could not search for "hal(": the server gave no reason. Change the search to try again.');
  });

  it('says an error page was sent, rather than reading out its source', () => {
    expect(said('<!doctype html><html><body><h1>502 Bad Gateway</h1><script>x()</script></body></html>')).toBe(
      'Could not search for "hal(": the server answered with an error page. Change the search to try again.'
    );
  });

  it('cuts a very long reason short', () => {
    const message = said('x'.repeat(1000));
    expect(message).not.toContain('x'.repeat(201));
    expect(message).toContain('x'.repeat(200) + '…');
  });

  it('says a network failure as the browser words it', () => {
    expect(searchFailure('hal', new TypeError('Failed to fetch'))).toBe(
      'Could not search for "hal": Failed to fetch. Change the search to try again.'
    );
  });
});
