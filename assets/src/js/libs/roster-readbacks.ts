// What the roster read back from committee-info that only the board decides - a body established, ended or
// renamed, a chair or an officer changed, by hand or by Whimsy - and the board decision it found for each
// (`GET /api/roster/readbacks`, `app.roster.readback`).

import { jsonRequest } from '@/js/http';
import { rosterApi } from '@/js/libs/roster-record';

export interface Readback {
  at: string;
  bodyId: string;
  bodyName: string;
  /** `established`, `ended`, `renamed`, `chair` or `holder` */
  change: string;
  summary: string;
  /** for a change of who holds a chair or an office: who before and after */
  was: string | null;
  now: string | null;
  decisionTitle: string | null;
  /** the meeting the decision was made at, `YYYY-MM-DD` */
  decisionAgenda: string | null;
  /** whether the decision found names who holds the seat now */
  decisionSaysWho: boolean;
  /** false where the board's decisions could not be read, and nothing was looked for */
  checked: boolean;
}

/** The requests the page makes. */
export interface ReadbacksApi {
  readbacks(): Promise<Response>;
  named(uids: string[]): Promise<Response>;
}

export const readbacksApi: ReadbacksApi = {
  readbacks: () => fetch('/api/roster/readbacks', jsonRequest('GET')),
  named: rosterApi.named
};
