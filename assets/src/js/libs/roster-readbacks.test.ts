import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { readbacksApi } from '@/js/libs/roster-readbacks';

describe('readbacksApi', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn(() => Promise.resolve(new Response('[]', { status: 200 })));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("asks the roster's route for what it read back, and names as the roster page does", async () => {
    await readbacksApi.readbacks();
    expect((fetchMock.mock.calls.at(-1) as [string])[0]).toBe('/api/roster/readbacks');
    await readbacksApi.named(['amy', 'bt']);
    expect((fetchMock.mock.calls.at(-1) as [string])[0]).toBe('/api/roster/named?uid=amy&uid=bt');
  });
});
