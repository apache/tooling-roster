// Reading a fetch Response the way the whole tool reads one: a non-ok answer is an error
// whose message is the body the server sent, so whoever made the call can put it straight
// in front of the user.

/** Resolves to the response body as text, rejecting with that text when the response is not ok. */
export async function readText(response: Response): Promise<string> {
  if (!response.ok) {
    throw new Error(await response.text());
  }
  return await response.text();
}

/** Resolves to the response body parsed as JSON, rejecting with its text when the response is not ok. */
export async function readJson<T = unknown>(response: Response): Promise<T> {
  if (!response.ok) {
    throw new Error(await response.text());
  }
  return (await response.json()) as T;
}

/**
 * Which websocket connection a request was made from.
 *
 * The server answers a mutating request with what it changed and tells the user's other
 * windows to load it again. Naming this window is how it is left out of that: it already
 * has the answer, and fetching it a second time re-renders the control under the pointer
 * (#609). See `requesting_socket` in app/api/websocket.py.
 */
export const SOCKET_UUID_HEADER = 'X-BAT-Socket-UUID';

/**
 * The init for a request whose body, if it has one, is json.
 *
 * The three headers answer different questions and are decided separately. `Content-Type`
 * describes the body being sent, so it goes on exactly the requests that carry one.
 * `Accept` says what the caller will do with the answer, which is not always json: most of
 * these endpoints return it, but `pending-diff` returns text/plain and the `/api/draft/*`
 * nine return a rendered template. It defaults to json and the caller says otherwise.
 * `X-BAT-Socket-UUID` says which window is asking, and is sent only when there is a
 * websocket connection to name.
 *
 * This lives here rather than at the call site because that is how it drifted: the pair was
 * written out at sixty-six places in the api client, and seven GETs and seven POSTs ended
 * up announcing a json body they did not have (#699). Decided once, there is nothing left
 * to get wrong at the sixty-seventh.
 */
export function jsonRequest(
  method: string,
  body?: unknown,
  accept: string = 'application/json',
  socketUuid?: string
): RequestInit {
  const headers: Record<string, string> = { Accept: accept };
  if (socketUuid !== undefined) {
    headers[SOCKET_UUID_HEADER] = socketUuid;
  }

  if (body === undefined) {
    return { method, headers };
  }

  headers['Content-Type'] = 'application/json';
  return { method, headers, body: JSON.stringify(body) };
}
