// The people a search box offers. Every dialog that names someone - attendance, the
// officer appointments, the initial PMC members - asks the roster the same question.

import { readJson } from '@/js/http';
import type { User } from '@/js/libs/accounts';

/** The part of the Server this needs, so it can be exercised without one. */
export interface UserSearchServer {
  fetchUsers(searchTerm: string): Promise<Response>;
}

/**
 * The users matching what has been typed, or none at all until there is enough of it to
 * be worth asking - a one-letter search matches most of the foundation.
 */
export async function searchUsers(server: UserSearchServer, term: string, minLength = 2): Promise<User[]> {
  if (term.length < minLength) {
    return [];
  }
  const found = await readJson<{ data: User[] }>(await server.fetchUsers(term));
  return found.data;
}

/** How much of the server's reason a failed search shows at its field. */
const REASON_LENGTH = 200;

/**
 * What a failed search says at its field: what failed, why, and what to do next - never that the
 * search found nobody, which is what an emptied list of results would otherwise be read as.
 *
 * The reason is the server's own words. `/api/roster/accounts` refuses a search with a JSON body,
 * `{"error": "..."}`, which `readJson` passes on whole as the message, so the reason is taken out
 * of it; any other body is used as it is.
 */
export function searchFailure(term: string, error: unknown): string {
  const message = (error instanceof Error ? error.message : String(error)).trim();
  let why = message;
  try {
    const parsed: unknown = JSON.parse(message);
    if (parsed !== null && typeof parsed === 'object' && typeof (parsed as { error?: unknown }).error === 'string') {
      why = (parsed as { error: string }).error;
    }
  } catch {
    // not JSON: the body is the reason as it stands
  }
  // A body that says nothing, or a proxy's error page in place of the server's answer, is no reason
  // a reader can use; and the body is the server's, so its length is not ours to promise.
  if (why === '') why = 'the server gave no reason';
  else if (why.startsWith('<')) why = 'the server answered with an error page';
  else if (why.length > REASON_LENGTH) why = `${why.slice(0, REASON_LENGTH)}…`;
  return `Could not search for "${term}": ${why}. Change the search to try again.`;
}
