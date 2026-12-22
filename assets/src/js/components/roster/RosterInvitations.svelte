<script lang="ts">
  import { Alert, Button, Input, Label, Modal, ModalBody, ModalFooter, ModalHeader } from '@sveltestrap/sveltestrap';
  import { formatInLocalTimeZone } from '@/js/date';
  import { refusal, voteArchiveUrl, type RosterMay } from '@/js/libs/roster-record';
  import {
    invitationApi,
    invitee,
    mayWithdraw,
    stateOf,
    type Draft,
    type Invitation,
    type InvitationApi,
    type Inviting
  } from '@/js/libs/roster-invitations';

  // A PMC's invitations: somebody it voted in who has no account yet, mailed from the member who invites
  // them, the private list copied. Drawn only for whoever may invite - anybody on the PMC, and the Secretary;
  // not an admin - since it holds names and addresses of people who are not committers yet. The mail is read
  // before it is sent.
  interface Props {
    recordId: string;
    bodyName: string;
    api?: InvitationApi;
  }

  let { recordId, bodyName, api = invitationApi }: Props = $props();

  let allowed = $state(false);
  // where the votes the form asks a link to are held, as the roster names the list
  let privateList: string | null = $state(null);
  let invitations: Invitation[] | undefined = $state(undefined);
  let loadError: string | undefined = $state(undefined);
  let actionError: string | undefined = $state(undefined);
  let done: string | undefined = $state(undefined);
  let busy = $state(false);
  let reads = 0;

  const load = async () => {
    const read = ++reads;
    try {
      const mayResponse = await api.may(recordId);
      if (read !== reads) {
        return;
      }
      if (!mayResponse.ok) {
        // said whoever is reading, as a member told nothing would take the invitations to be gone; read before the
        // guard is asked again, as a newer read may have answered while it was read
        const refused = await refusal(mayResponse);
        if (read === reads) {
          loadError = `Could not ask whether you may invite to ${bodyName}: ${refused}`;
        }
        return;
      }
      const may = (await mayResponse.json()) as RosterMay;
      if (read !== reads) {
        return;
      }
      if (!may.invite) {
        // the newest reading says so: nothing an older one showed stays, the card with it
        allowed = false;
        loadError = undefined;
        return;
      }
      allowed = true;
      privateList = may.private_list;
      const listed = await api.list(recordId);
      if (read !== reads) {
        return;
      }
      if (!listed.ok) {
        // read before the guard is asked again: a newer read may have answered while it was read
        const refused = await refusal(listed);
        if (read === reads) {
          loadError = `Could not read the invitations to ${bodyName}: ${refused}`;
        }
        return;
      }
      const nextInvitations = (await listed.json()) as Invitation[];
      if (read !== reads) {
        return;
      }
      invitations = nextInvitations;
      loadError = undefined;
    } catch (e) {
      if (read === reads) {
        loadError = `Could not read the invitations to ${bodyName}: ${e}`;
      }
    }
  };

  $effect(() => {
    void load();
  });

  // --- inviting -----------------------------------------------------------------------------------

  let name = $state('');
  let email = $state('');
  let pmc = $state(false);
  let vote = $state('');
  let draft: Draft | undefined = $state(undefined);
  // what the draft was made from, which is what is sent: the form may change while the draft is read
  let drafted: Inviting | undefined = undefined;
  // what to send by hand, where BAT had no mail server to send it with
  let unsent: { to: string; cc: string | null; subject: string; text: string } | undefined = $state(undefined);

  const inviting = (): Inviting => ({ name: name.trim(), email: email.trim(), pmc, vote: vote.trim() || undefined });

  const read = async (event: SubmitEvent) => {
    event.preventDefault();
    if (busy) {
      return;
    }
    busy = true;
    actionError = undefined;
    done = undefined;
    try {
      const asked = inviting();
      const response = await api.draft(recordId, asked);
      if (response.ok) {
        draft = (await response.json()) as Draft;
        drafted = asked;
      } else {
        actionError = await refusal(response);
      }
    } catch (e) {
      actionError = `${e}`;
    }
    busy = false;
  };

  const send = async () => {
    const sending = draft;
    const asked = drafted;
    if (busy || sending === undefined || asked === undefined) {
      return;
    }
    busy = true;
    actionError = undefined;
    try {
      const response = await api.invite(recordId, asked);
      if (response.ok) {
        const kept = (await response.json()) as Invitation & { text: string };
        draft = undefined;
        if (kept.mailed) {
          done = `Invitation sent to ${kept.name}.`;
        } else {
          unsent = { to: sending.to, cc: sending.cc, subject: sending.subject, text: kept.text };
        }
        name = email = vote = '';
        pmc = false;
      } else {
        actionError = await refusal(response);
      }
    } catch (e) {
      actionError = `${e}`;
    }
    await load();
    busy = false;
  };

  const withdraw = async (invitation: Invitation) => {
    if (busy) {
      return;
    }
    busy = true;
    actionError = undefined;
    done = undefined;
    try {
      const response = await api.withdraw(recordId, invitation.id);
      if (response.ok) {
        done = `Invitation to ${invitee(invitation)} withdrawn.`;
      } else {
        actionError = `Could not withdraw the invitation to ${invitee(invitation)}: ${await refusal(response)}`;
      }
    } catch (e) {
      actionError = `Could not withdraw the invitation to ${invitee(invitation)}: ${e}`;
    }
    await load();
    busy = false;
  };
</script>

{#if loadError !== undefined && !allowed}
  <Alert color="danger" class="p-2 d-flex justify-content-between align-items-center gap-2">
    <p class="mb-0">{loadError}</p>
    <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
  </Alert>
{/if}

{#if allowed}
  <div class="card mb-3" id="invitations">
    <div class="card-header">
      <h4>Invitations</h4>
    </div>
    <div class="card-body">
      <p class="bat-roster-hint mt-0">
        Somebody the PMC voted in who has no account yet. BAT mails the invitation from you, with the private list of
        {bodyName} copied. Only the PMC and the Secretary see this list.
      </p>

      {#if loadError !== undefined}
        <Alert color="danger" class="p-2 d-flex justify-content-between align-items-center gap-2">
          <p class="mb-0">{loadError}</p>
          <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
        </Alert>
      {/if}

      {#if invitations !== undefined && invitations.length === 0}
        <div class="bat-empty">
          <b>No invitations</b>
          Invite somebody the PMC voted in below.
        </div>
      {:else if invitations !== undefined}
        <div class="table-scroll">
          <table class="table" id="roster-invitations-table">
            <thead>
              <tr>
                <th scope="col">Invited</th>
                <th scope="col">As</th>
                <th scope="col">By</th>
                <th scope="col">When</th>
                <th scope="col">State</th>
                <th scope="col"><span class="visually-hidden">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {#each invitations as invitation (invitation.id)}
                <tr>
                  <td>
                    <span class="bat-person">
                      <span class="bat-person-name">{invitee(invitation)}</span>
                      <span class="bat-person-sub">
                        <span class="bat-person-uid">{invitation.email ?? 'erased once accepted or withdrawn'}</span>
                      </span>
                    </span>
                  </td>
                  <td>{invitation.pmc ? 'Committer and PMC member' : 'Committer'}</td>
                  <td><a href="/people/{invitation.by}">{invitation.by}</a></td>
                  <td class="bat-roster-day">
                    <time datetime={invitation.at}>{formatInLocalTimeZone(invitation.at)}</time>
                    {#if invitation.vote}<div>
                        <a href={invitation.vote} rel="noopener noreferrer">the vote</a>
                      </div>{/if}
                  </td>
                  <td>{stateOf(invitation)}</td>
                  <td class="text-end">
                    {#if mayWithdraw(invitation)}
                      <Button
                        color="secondary"
                        outline
                        size="sm"
                        aria-label="Withdraw the invitation to {invitee(invitation)}"
                        disabled={busy}
                        onclick={() => void withdraw(invitation)}>
                        Withdraw
                      </Button>
                    {/if}
                  </td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}

      {#if actionError !== undefined && draft === undefined}
        <Alert color="danger" class="p-2 mt-2"><p class="mb-0">{actionError}</p></Alert>
      {/if}
      <p class="bat-roster-done" role="status">{done ?? ''}</p>

      <form class="bat-roster-add" onsubmit={read} novalidate>
        <div>
          <Label for="roster-invite-name">Name</Label>
          <Input id="roster-invite-name" bind:value={name} autocomplete="off" />
        </div>
        <div>
          <Label for="roster-invite-email">Email</Label>
          <Input id="roster-invite-email" type="email" bind:value={email} autocomplete="off" />
        </div>
        <Input type="checkbox" id="roster-invite-pmc" label="Offer the PMC seat as well" bind:checked={pmc} />
        <div>
          <Label for="roster-invite-vote">Vote</Label>
          <Input
            id="roster-invite-vote"
            type="url"
            placeholder="https://lists.apache.org/thread/4x0zq1mk8kq3v5lq2c9yq7r0n6d2bh3f"
            aria-describedby="roster-invite-vote-hint"
            bind:value={vote} />
          <div class="bat-roster-hint" id="roster-invite-vote-hint">
            Optional. The link to the [RESULT][VOTE] thread on lists.apache.org.
            {#if privateList}
              Find it in the
              <!-- no whitespace before the arrow: a space there is underlined with the link -->
              <!-- prettier-ignore -->
              <a id="roster-invite-vote-archive" href={voteArchiveUrl(privateList)} target="_blank" rel="noopener noreferrer"
                >VOTE threads of the last 30 days on {privateList}<i class="bi bi-box-arrow-up-right bat-check-away" aria-hidden="true"></i></a>
              after signing in with your Apache account.
            {/if}
          </div>
        </div>
        <div>
          <Button color="secondary" type="submit" id="btn-read-invitation" aria-busy={busy && draft === undefined}>
            Read the invitation
          </Button>
        </div>
      </form>
    </div>
  </div>
{/if}

<Modal isOpen={draft !== undefined} toggle={() => (draft = busy ? draft : undefined)} size="lg">
  <ModalHeader>Send this invitation</ModalHeader>
  <ModalBody>
    {#if actionError !== undefined}
      <Alert color="danger" class="p-2"><p class="mb-0">{actionError}</p></Alert>
    {/if}
    {#if draft !== undefined}
      <dl class="bat-invitation-headers">
        <dt>From</dt>
        <dd>{draft.from}</dd>
        <dt>To</dt>
        <dd>{draft.to}</dd>
        <dt>Cc</dt>
        <dd>{draft.cc ?? 'nobody: BAT knows no private list for ' + bodyName}</dd>
        <dt>Subject</dt>
        <dd>{draft.subject}</dd>
      </dl>
      <pre class="bat-invitation-text">{draft.text}</pre>
    {/if}
  </ModalBody>
  <ModalFooter>
    <Button color="primary" id="btn-send-invitation" aria-busy={busy} onclick={send}>
      {busy ? 'Sending' : 'Send invitation'}
    </Button>
    <Button color="secondary" onclick={() => (draft = busy ? draft : undefined)}>Cancel</Button>
  </ModalFooter>
</Modal>

<Modal isOpen={unsent !== undefined} toggle={() => (unsent = undefined)} size="lg">
  <ModalHeader>Send this yourself</ModalHeader>
  <ModalBody>
    {#if unsent !== undefined}
      <p>
        BAT has no mail server, so it kept the invitation and did not send it. Send it to {unsent.to}{unsent.cc
          ? `, copied to ${unsent.cc}`
          : ''}, with the subject “{unsent.subject}”:
      </p>
      <pre class="bat-invitation-text">{unsent.text}</pre>
    {/if}
  </ModalBody>
  <ModalFooter>
    <Button color="secondary" onclick={() => (unsent = undefined)}>Close</Button>
  </ModalFooter>
</Modal>
