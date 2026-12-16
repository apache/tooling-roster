// A PMC's invitations, as its page reads and makes them: somebody the PMC voted in who has no account yet,
// mailed from the member who invites them. They are kept in the roster's own database; only the PMC's
// members, the Secretary and an admin are answered.

import { jsonRequest } from '@/js/http';

export interface Invitation {
  id: string;
  /** erased, with the address, once the invitation is accepted - the ICLA filed - or withdrawn */
  name: string | null;
  email: string | null;
  /** whether the PMC seat was offered as well */
  pmc: boolean;
  vote: string | null;
  by: string;
  at: string;
  /** `invited`, `withdrawn`, `icla-filed`, `account-requested` or `account-created` */
  state: string;
  stateAt: string | null;
  /** whether BAT sent it, or had no mail server and kept it for the member to send */
  mailed: boolean;
  uid: string | null;
}

export interface Inviting {
  name: string;
  email: string;
  pmc: boolean;
  vote?: string;
}

/** The mail as it would go, for the member to read first. */
export interface Draft {
  from: string;
  to: string;
  cc: string | null;
  subject: string;
  text: string;
}

export interface InvitationApi {
  may(id: string): Promise<Response>;
  list(id: string): Promise<Response>;
  draft(id: string, inviting: Inviting): Promise<Response>;
  invite(id: string, inviting: Inviting): Promise<Response>;
  withdraw(id: string, invitation: string): Promise<Response>;
}

const path = (id: string) => `/api/roster/record/${encodeURIComponent(id)}`;

export const invitationApi: InvitationApi = {
  may: (id) => fetch(`${path(id)}/may`, jsonRequest('GET')),
  list: (id) => fetch(`${path(id)}/invitations`, jsonRequest('GET')),
  draft: (id, inviting) => fetch(`${path(id)}/invitations/draft`, jsonRequest('POST', inviting)),
  invite: (id, inviting) => fetch(`${path(id)}/invitations`, jsonRequest('POST', inviting)),
  withdraw: (id, invitation) =>
    fetch(`${path(id)}/invitations/${encodeURIComponent(invitation)}/withdraw`, jsonRequest('POST'))
};

/** What became of an invitation, in words. */
export function stateOf(invitation: Invitation): string {
  return (
    {
      invited: invitation.mailed ? 'Invited' : 'Kept, not sent',
      withdrawn: 'Withdrawn',
      'icla-filed': 'ICLA filed',
      'account-requested': 'Account requested',
      'account-created': 'Account created'
    }[invitation.state] ?? invitation.state
  );
}

/** Whether an invitation may be withdrawn: only before it is accepted - once the ICLA is filed, what
 * follows is the account. */
export function mayWithdraw(invitation: Invitation): boolean {
  return invitation.state === 'invited';
}

/** Who was invited, in words: their name, or once it is erased, the account it led to where there is one. */
export function invitee(invitation: Invitation): string {
  return invitation.name ?? invitation.uid ?? 'Name erased';
}
