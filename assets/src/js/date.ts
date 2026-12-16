// Dates as the roster's pages say them: in the reader's own time zone, which a page draws in the browser because only
// the browser knows it. BAT's (apache/tooling-agenda, assets/src/js/date.ts), with only what the roster's islands use.

import { parseISO } from 'date-fns';
import { formatInTimeZone } from 'date-fns-tz';

/** `isoDate` in the reader's time zone, as `formatString` says it, or as `Wed, 18 Jun 2025, 21:30`.
 *
 * No time zone in the default: every one of these is already in the reader's own, so a suffix would restate the
 * browser's setting on every date - and on a phone it was the difference between a line fitting and not. */
export function formatInLocalTimeZone(isoDate: string, formatString: string | null = null) {
  const date = parseISO(isoDate);
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  return formatInTimeZone(date, tz, formatString ?? 'iii, d LLL yyyy, HH:mm');
}
