// The accounts the roster's pages name: the directory's, as the roster answers them (`GET /api/roster/accounts`,
// `GET /api/roster/named`). BAT's pages took the same from BAT core's users; the shapes are BAT's, so that the
// roster's islands, moved from BAT, read them unchanged.

/** An account a search offers: the uid, and the public name the directory has, or null. */
export interface User {
  uid: string;
  publicName: string | null;
}

/** What the record writes for a seat nobody holds: the chair or an office left vacant. */
export const VACANT = 'notinavail';

/** The url that asks `base` for the accounts matching `term`, as `?search=`.
 *
 * `URLSearchParams` writes a space as `+` where `encodeURIComponent` writes `%20`; both decode back to a space, and
 * a literal `+` becomes `%2B` either way. */
export function accountsSearchUrl(base: string, term: string): string {
  const [path, query = ''] = base.split('?');
  const params = new URLSearchParams(query);
  params.set('search', term);
  return `${path}?${params}`;
}
