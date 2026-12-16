import { describe, expect, it } from 'vitest';
import { jsonRequest, readJson, readText, SOCKET_UUID_HEADER } from '@/js/http';

const ok = (body: string) => new Response(body, { status: 200 });
const failed = (body: string) => new Response(body, { status: 500 });

describe('readText', () => {
  it('hands back the body of an ok response', async () => {
    await expect(readText(ok('Whereas, ...'))).resolves.toBe('Whereas, ...');
  });

  it('rejects with the body of a failed response, so it can be shown as the error', async () => {
    await expect(readText(failed('no such committee'))).rejects.toThrow('no such committee');
  });
});

describe('readJson', () => {
  it('parses the body of an ok response', async () => {
    await expect(readJson<{ id: string }>(ok('{"id": "whimsy"}'))).resolves.toEqual({ id: 'whimsy' });
  });

  it('rejects with the text of a failed response rather than trying to parse it', async () => {
    await expect(readJson(failed('not a director'))).rejects.toThrow('not a director');
  });
});

describe('jsonRequest', () => {
  const headersOf = (init: RequestInit) => init.headers as Record<string, string>;

  // #699: a Content-Type describes a body. Seven GETs used to send one anyway, and the
  // only reason they disagreed with the other nine was that the pair was written out by
  // hand at every call. These two tests are what stops the sixty-seventh call drifting.
  it('sends no Content-Type when there is no body', () => {
    const init = jsonRequest('GET');

    expect(headersOf(init)).toEqual({ Accept: 'application/json' });
    expect(init.body).toBeUndefined();
  });

  it('sends Content-Type when there is a body', () => {
    const init = jsonRequest('POST', { projectId: 'whimsy' });

    expect(headersOf(init)).toEqual({
      Accept: 'application/json',
      'Content-Type': 'application/json'
    });
  });

  // A POST with nothing to send is the same case as a GET, and there are seven of those
  // too - the toggles and the clear-seen-comments call.
  it('sends no Content-Type on a body-less POST either', () => {
    expect(headersOf(jsonRequest('POST'))).toEqual({ Accept: 'application/json' });
  });

  it('asks for json whatever the method', () => {
    for (const method of ['GET', 'POST', 'PUT', 'DELETE']) {
      expect(headersOf(jsonRequest(method)).Accept).toBe('application/json');
    }
  });

  it('carries the method through', () => {
    expect(jsonRequest('DELETE').method).toBe('DELETE');
    expect(jsonRequest('PUT', { id: 1 }).method).toBe('PUT');
  });

  it('serialises the body as json', () => {
    expect(jsonRequest('POST', { months: [1, 4] }).body).toBe('{"months":[1,4]}');
  });

  // `undefined` is what a caller passing no body looks like from in here; `null` is a
  // body the caller meant to send, and JSON.stringify(null) is a legitimate payload.
  it('treats an explicit null as a body rather than as no body', () => {
    const init = jsonRequest('POST', null);

    expect(headersOf(init)['Content-Type']).toBe('application/json');
    expect(init.body).toBe('null');
  });
});

describe('jsonRequest Accept', () => {
  const headersOf = (init: RequestInit) => init.headers as Record<string, string>;

  // Accept says what the caller will do with the answer, and it is not always json:
  // /pending-diff returns text/plain and the /api/draft/* endpoints render a template.
  // Routing every call through one helper is what nearly lost postPendingDiff its
  // `Accept: text/plain`, so the override has a test of its own.
  it('asks for json unless told otherwise', () => {
    expect(headersOf(jsonRequest('POST', { changes: [1] })).Accept).toBe('application/json');
  });

  it('takes the accept the caller names, with a body', () => {
    expect(headersOf(jsonRequest('POST', { changes: [1] }, 'text/plain')).Accept).toBe('text/plain');
  });

  it('takes it without a body too', () => {
    expect(headersOf(jsonRequest('GET', undefined, 'text/plain')).Accept).toBe('text/plain');
  });

  // The body is still json even when the answer will not be.
  it('still declares a json body when the answer is text', () => {
    expect(headersOf(jsonRequest('POST', { changes: [1] }, 'text/plain'))['Content-Type']).toBe('application/json');
  });
});

describe('jsonRequest socket uuid', () => {
  const headersOf = (init: RequestInit) => init.headers as Record<string, string>;

  // #609: the header is what lets the server leave this window out of the reload it sends
  // the user's other windows. A window with no connection to name must send nothing at all
  // rather than an empty one - the server reads a header that is there as a claim about a
  // connection, and "" names none.
  it('names the connection the request is made from', () => {
    expect(headersOf(jsonRequest('POST', { read: true }, undefined, 'sock-1'))[SOCKET_UUID_HEADER]).toBe('sock-1');
  });

  it('names it on a body-less request too', () => {
    expect(headersOf(jsonRequest('POST', undefined, undefined, 'sock-1'))[SOCKET_UUID_HEADER]).toBe('sock-1');
  });

  it('sends no such header when there is no connection to name', () => {
    expect(headersOf(jsonRequest('POST', { read: true }))).not.toHaveProperty(SOCKET_UUID_HEADER);
    expect(headersOf(jsonRequest('POST', { read: true }, undefined, undefined))).not.toHaveProperty(SOCKET_UUID_HEADER);
  });

  it('leaves the other headers as they were', () => {
    expect(headersOf(jsonRequest('POST', { read: true }, 'text/plain', 'sock-1'))).toEqual({
      Accept: 'text/plain',
      'Content-Type': 'application/json',
      [SOCKET_UUID_HEADER]: 'sock-1'
    });
  });
});
