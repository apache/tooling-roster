<script lang="ts">
  import { Alert, Button, Input, Label, Modal, ModalBody, ModalFooter, ModalHeader } from '@sveltestrap/sveltestrap';
  import PersonSearch from '@/js/components/roster/PersonSearch.svelte';
  import type { User } from '@/js/libs/accounts';
  import {
    currentMembers,
    listedMembers,
    mayRemove,
    pmcTooRefused,
    refusal,
    optional,
    rosterApi,
    rosterChanged,
    onRosterChanged,
    today,
    voteArchiveUrl,
    type Circle,
    type MemberList,
    type Named,
    type Membership,
    type RosterApi,
    type RosterBody,
    type RosterMay
  } from '@/js/libs/roster-record';

  // One of a body's lists as the roster records it - its PMC, or its committers - with the changes the
  // reader may make to it. What may be changed is the roster's answer (`may`); the write decides again.
  // The list is read back after every change, so it shows what the roster holds rather than what was
  // asked of it.
  interface Props {
    recordId: string;
    bodyName: string;
    list: MemberList;
    /**
     * what the body calls its `pmc` list: an office's is its advisory committee, which has no chair, and
     * a board or President's committee's is the committee itself, whose chair adds nobody
     */
    committee?: Circle;
    api?: RosterApi;
  }

  let { recordId, bodyName, list, committee = 'PMC', api = rosterApi }: Props = $props();

  // who adds to a body's `pmc` list, for a reader who may not
  const ADDERS = {
    PMC: 'The chair of the PMC',
    'advisory committee': 'The officer or the Secretary',
    committee: 'The Secretary'
  } as const;

  const noun = $derived(list === 'pmc' ? `${committee} member` : 'committer');
  const nounAtStart = $derived(noun.charAt(0).toUpperCase() + noun.slice(1));
  const group = $derived.by(() => {
    if (list === 'committers') {
      return `the committers of ${bodyName}`;
    }
    return committee === 'committee' ? bodyName : `the ${committee} of ${bodyName}`;
  });
  const chaired = $derived(list === 'pmc' && committee !== 'advisory committee');
  const adder = $derived(list === 'committers' ? 'Anybody on the PMC' : ADDERS[committee]);

  let body: RosterBody | undefined = $state(undefined);
  let may: RosterMay | undefined = $state(undefined);
  let names: Record<string, Named> = $state({});
  // whether the roster could not say what the reader may change, so that nothing offered is explained
  let unasked = $state(false);
  let loadError: string | undefined = $state(undefined);
  let actionError: string | undefined = $state(undefined);
  let done: string | undefined = $state(undefined);
  // what is in flight: 'add', or the uid being taken off
  let busy: string | undefined = $state(undefined);

  // answers are taken only from the newest read: one that was overtaken says nothing about now
  let reads = 0;

  const members = $derived(body === undefined ? undefined : listedMembers(body, list, committee));
  const mayAdd = $derived.by(() => {
    const allowed: RosterMay | undefined = may;
    return allowed !== undefined && allowed[list].add;
  });
  const anyRemovable = $derived.by(() => {
    const allowed: RosterMay | undefined = may;
    return allowed !== undefined && (members ?? []).some((member) => mayRemove(allowed, list, member.uid, body?.chair));
  });

  const nameOf = (uid: string) => names[uid]?.name ?? uid;
  // the reader's own row is a leave: any committer's they may take off, and on the PMC only a member's
  const isSelf = (uid: string) =>
    may?.uid === uid && (list === 'committers' ? may.committers.remove !== null : may.pmc.remove === 'self');

  const load = async () => {
    const read = ++reads;
    try {
      // the list is the body's alone: without what the reader may change it is shown and nothing is
      // offered, and a name that cannot be had leaves the uid, which still says who it is
      const [bodyResponse, nextMay] = await Promise.all([
        api.body(recordId),
        optional<RosterMay>(() => api.may(recordId))
      ]);
      if (read !== reads) {
        return;
      }
      if (!bodyResponse.ok) {
        // read before the guard is asked again: a newer read may have answered while it was read
        const refused = await refusal(bodyResponse);
        if (read === reads) {
          loadError = `Could not read the roster of ${bodyName}: ${refused}`;
        }
        return;
      }
      const nextBody = (await bodyResponse.json()) as RosterBody;
      const unnamed = (listedMembers(nextBody, list, committee) ?? [])
        .map((m) => m.uid)
        .filter((uid) => !(uid in names));
      const named = unnamed.length > 0 ? ((await optional<Named[]>(() => api.named(unnamed))) ?? []) : [];
      if (read !== reads) {
        return;
      }
      for (const person of named) {
        names[person.uid] = person;
      }
      body = nextBody;
      may = nextMay;
      unasked = nextMay === undefined;
      loadError = undefined;
    } catch (e) {
      if (read === reads) {
        loadError = `Could not read the roster of ${bodyName}: ${e}`;
      }
    }
  };

  $effect(() => {
    void load();
  });

  // a change made elsewhere on the page - a chair resigned - changes who this list names as chair
  $effect(() => onRosterChanged(recordId, () => void load()));

  // --- adding -------------------------------------------------------------------------------------

  let searchBox: PersonSearch | undefined = $state(undefined);
  let chosen: User | undefined = $state(undefined);
  let joined = $state(today());
  let joinedError: string | undefined = $state(undefined);
  // for a committer: the PMC's vote, which the notice to its private list quotes
  let vote = $state('');
  let addFieldError: string | undefined = $state(undefined);

  const displayName = (user: User) => user.publicName ?? user.uid;

  // a choice made answers the question the field error asked
  $effect(() => {
    if (chosen !== undefined) {
      addFieldError = undefined;
    }
  });

  const add = async (event: SubmitEvent) => {
    event.preventDefault();
    if (busy !== undefined) {
      return;
    }
    if (chosen === undefined) {
      addFieldError = `Choose who to add from the names the search offers.`;
      return;
    }
    // a date field emptied is no day, which the roster refuses; today is what it starts as
    if (joined === '') {
      joinedError = `Give the day they joined.`;
      return;
    }
    const person = chosen;
    busy = 'add';
    actionError = undefined;
    done = undefined;
    try {
      const response = await api.add(recordId, list, person.uid, joined, list === 'committers' ? vote : undefined);
      if (response.ok) {
        // the name the list is drawn with when it is read again: the public one, or the uid bare
        if (person.publicName) {
          names[person.uid] = { uid: person.uid, name: person.publicName };
        }
        done = `${nounAtStart} added: ${displayName(person)}.`;
        rosterChanged(recordId);
        searchBox?.clear();
        joined = today();
        vote = '';
      } else {
        actionError = `Could not add ${displayName(person)}: ${await refusal(response)}`;
      }
    } catch (e) {
      actionError = `Could not add ${displayName(person)}: ${e}`;
    }
    await load();
    busy = undefined;
  };

  // --- taking off ---------------------------------------------------------------------------------

  let leaving: Membership | undefined = $state(undefined);
  let left = $state(today());
  let leftError: string | undefined = $state(undefined);
  // a committer on the PMC leaving the committers chooses whether they leave the PMC too, in one write
  let pmcToo = $state(false);

  // typed copies, as `mayAdd` takes: TypeScript reads a `$state(undefined)` here as never set (svelte-check)
  const onThePmc = $derived.by(() => {
    const allowed: RosterMay | undefined = may;
    const held: RosterBody | undefined = body;
    return (
      list === 'committers' &&
      allowed !== undefined &&
      held !== undefined &&
      (currentMembers(held, 'pmc') ?? []).some((m) => m.uid === allowed.uid)
    );
  });
  const pmcTooWhyNot = $derived.by(() => {
    const allowed: RosterMay | undefined = may;
    const held: RosterBody | undefined = body;
    return allowed === undefined ? undefined : pmcTooRefused(allowed, held?.chair, bodyName);
  });
  // only ever the reader's own choice, and only where the roster would take it
  const bothChosen = $derived.by(() => {
    const member: Membership | undefined = leaving;
    return member !== undefined && isSelf(member.uid) && onThePmc && pmcToo && pmcTooWhyNot === undefined;
  });
  const leavingWhat = $derived(bothChosen ? `the committers and the PMC of ${bodyName}` : group);
  const leaveLabel = $derived(list === 'pmc' ? `Leave the ${committee}` : 'Leave the committers');

  const ask = (member: Membership) => {
    leaving = member;
    left = today();
    leftError = undefined;
    actionError = undefined;
    pmcToo = false;
  };

  const closeAsk = () => {
    if (busy === undefined) {
      leaving = undefined;
    }
  };

  const remove = async () => {
    if (leaving === undefined || busy !== undefined) {
      return;
    }
    if (left === '') {
      leftError = `Give the day they left.`;
      return;
    }
    const member = leaving;
    const self = isSelf(member.uid);
    const what = leavingWhat;
    const failed = self ? `Could not leave ${what}` : `Could not remove ${nameOf(member.uid)}`;
    busy = member.uid;
    done = undefined;
    try {
      const response = await (bothChosen
        ? api.remove(recordId, list, member.uid, left, true)
        : api.remove(recordId, list, member.uid, left));
      if (response.ok) {
        rosterChanged(recordId);
        done = self ? `You left ${what}.` : `${nounAtStart} removed: ${nameOf(member.uid)}.`;
      } else {
        actionError = `${failed}: ${await refusal(response)}`;
      }
    } catch (e) {
      actionError = `${failed}: ${e}`;
    }
    leaving = undefined;
    await load();
    // after the read, so the row it took off is not offered again in between
    busy = undefined;
  };

  const removeLabel = (uid: string) => (isSelf(uid) ? leaveLabel : 'Remove');
</script>

<div class="bat-roster-list" aria-busy={body === undefined && loadError === undefined}>
  {#if list === 'committers' && may !== undefined && !may.of_record && may.committers.add}
    <p class="bat-roster-hint mt-0">
      Committers are the roster's own. The PMC itself is changed in committee-info.txt until the roster is of record.
    </p>
  {/if}

  {#if loadError !== undefined}
    <Alert color="danger" class="p-2 d-flex justify-content-between align-items-center gap-2">
      <p class="mb-0">{loadError}</p>
      <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
    </Alert>
  {/if}

  {#if members === null}
    <div class="bat-empty">
      <b>The roster does not track the committers of {bodyName} yet</b>
      {mayAdd ? 'Adding the first committer starts the list.' : 'Anybody on the PMC starts the list.'}
    </div>
  {:else if members !== undefined && members.length === 0}
    <div class="bat-empty">
      <b>No {noun}s recorded</b>
      {mayAdd ? `Add the first ${noun} below.` : `${adder} adds them.`}
    </div>
  {:else if members !== undefined}
    <div class="table-scroll">
      <table class="table" id="roster-{list}-table">
        <thead>
          <tr>
            <th scope="col">{list === 'pmc' ? 'Member' : 'Committer'}</th>
            <th scope="col">Joined</th>
            {#if chaired}<th scope="col">Role</th>{/if}
            {#if anyRemovable}<th scope="col"><span class="visually-hidden">Actions</span></th>{/if}
          </tr>
        </thead>
        <tbody>
          {#each members as member (member.uid)}
            <tr>
              <td>
                <a class="bat-person" href="/people/{member.uid}">
                  <span class="bat-person-name">{nameOf(member.uid)}</span>
                  <span class="bat-person-sub">
                    <span class="bat-person-uid">{member.uid}</span>
                    {#if names[member.uid]?.standing}
                      <span class="bat-person-status">{names[member.uid]?.standing}</span>
                    {/if}
                  </span>
                </a>
              </td>
              <td class="bat-roster-day">
                {#if member.joined !== undefined && /^\d/.test(member.joined)}
                  {member.joined}
                {:else}
                  <span class="text-muted">—</span>
                {/if}
              </td>
              {#if chaired}
                <td>
                  {#if member.uid === body?.chair}<span class="bat-office">Chair</span>{/if}
                </td>
              {/if}
              {#if anyRemovable}
                <td class="text-end">
                  {#if may !== undefined && mayRemove(may, list, member.uid, body?.chair)}
                    <Button
                      color="danger"
                      outline
                      size="sm"
                      id="btn-remove-{list}-{member.uid}"
                      aria-label={isSelf(member.uid) ? `Leave ${group}` : `Remove ${nameOf(member.uid)} from ${group}`}
                      aria-busy={busy === member.uid}
                      onclick={() => ask(member)}>
                      {busy === member.uid ? 'Removing' : removeLabel(member.uid)}
                    </Button>
                  {/if}
                </td>
              {/if}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}

  {#if actionError !== undefined}
    <Alert color="danger" class="p-2 mt-2"><p class="mb-0">{actionError}</p></Alert>
  {/if}
  {#if unasked && members !== undefined}
    <p class="bat-roster-hint mb-0">
      The roster did not say what you may change here, so nothing is offered. Reload the page to ask it again.
    </p>
  {/if}
  <p class="bat-roster-done" role="status">{done ?? ''}</p>

  {#if mayAdd}
    <form class="bat-roster-add" onsubmit={add} novalidate>
      <PersonSearch
        bind:this={searchBox}
        bind:chosen
        id="roster-{list}-who"
        label="Add {/^[aeiou]/.test(noun) ? 'an' : 'a'} {noun}"
        hint="Search by name or uid, then choose."
        error={addFieldError}
        exclude={(members ?? []).map((m) => m.uid)}
        fetchUsers={api.fetchUsers} />
      <div>
        <Label for="roster-{list}-joined">Joined</Label>
        <Input
          id="roster-{list}-joined"
          type="date"
          max={today()}
          bind:value={joined}
          oninput={() => (joinedError = undefined)}
          aria-describedby={joinedError !== undefined ? `roster-${list}-joined-error` : undefined}
          aria-invalid={joinedError !== undefined} />
        {#if joinedError !== undefined}
          <div class="invalid-feedback d-block" id="roster-{list}-joined-error">{joinedError}</div>
        {/if}
      </div>
      {#if list === 'committers'}
        <div>
          <Label for="roster-committers-vote">Vote</Label>
          <Input
            id="roster-committers-vote"
            type="url"
            placeholder="https://lists.apache.org/thread/4x0zq1mk8kq3v5lq2c9yq7r0n6d2bh3f"
            aria-describedby="roster-committers-vote-hint"
            bind:value={vote} />
          <div class="bat-roster-hint" id="roster-committers-vote-hint">
            Optional. The link to the [RESULT][VOTE] thread on lists.apache.org. The notice to the private list of
            {bodyName} quotes it.
            {#if may?.private_list}
              Find it in the
              <!-- no whitespace before the arrow: a space there is underlined with the link -->
              <!-- prettier-ignore -->
              <a id="roster-committers-vote-archive" href={voteArchiveUrl(may.private_list)} target="_blank" rel="noopener noreferrer"
                >VOTE threads of the last 30 days on {may.private_list}<i class="bi bi-box-arrow-up-right bat-check-away" aria-hidden="true"></i></a>
              after signing in with your Apache account.
            {/if}
          </div>
        </div>
      {/if}
      <div>
        <Button color="secondary" type="submit" id="btn-add-{list}" aria-busy={busy === 'add'}>
          {busy === 'add' ? 'Adding' : `Add ${noun}`}
        </Button>
      </div>
    </form>
  {/if}
</div>

<Modal isOpen={leaving !== undefined} toggle={closeAsk}>
  <ModalHeader>
    {leaving !== undefined && isSelf(leaving.uid) ? leaveLabel : `Remove ${noun}`}
  </ModalHeader>
  <ModalBody>
    {#if leaving !== undefined}
      <p>
        {isSelf(leaving.uid) ? `You leave ${leavingWhat}.` : `${nameOf(leaving.uid)} (${leaving.uid}) leaves ${group}.`}
        The roster keeps {bothChosen ? 'each membership' : 'the membership'}, with the day it ended.
        {#if list === 'committers' && isSelf(leaving.uid) && !onThePmc}Your access to {bodyName} ends.{/if}
      </p>
      {#if isSelf(leaving.uid) && onThePmc}
        <fieldset class="mb-3">
          <legend class="fs-6 mb-1">Your seat on the PMC</legend>
          <div class="form-check">
            <input
              class="form-check-input"
              type="radio"
              name="roster-pmc-too"
              id="roster-pmc-stay"
              value={false}
              bind:group={pmcToo}
              aria-describedby="roster-pmc-stay-access" />
            <label class="form-check-label" for="roster-pmc-stay">Stay on the PMC</label>
            <div class="bat-roster-hint mt-0" id="roster-pmc-stay-access">
              You keep your access to {bodyName}, as a member of its PMC.
            </div>
          </div>
          <div class="form-check">
            <input
              class="form-check-input"
              type="radio"
              name="roster-pmc-too"
              id="roster-pmc-leave"
              value={true}
              bind:group={pmcToo}
              disabled={pmcTooWhyNot !== undefined}
              aria-describedby="roster-pmc-leave-why" />
            <label class="form-check-label" for="roster-pmc-leave">Leave the PMC too</label>
            <div class="bat-roster-hint mt-0" id="roster-pmc-leave-why">
              {pmcTooWhyNot ?? `Your access to ${bodyName} ends.`}
            </div>
          </div>
        </fieldset>
      {/if}
      <Label for="roster-{list}-left">Left</Label>
      <Input
        id="roster-{list}-left"
        type="date"
        min={leaving.joined !== undefined && /^\d{4}-\d{2}-\d{2}$/.test(leaving.joined) ? leaving.joined : undefined}
        max={today()}
        bind:value={left}
        oninput={() => (leftError = undefined)}
        aria-describedby={leftError !== undefined ? `roster-${list}-left-error` : undefined}
        aria-invalid={leftError !== undefined} />
      {#if leftError !== undefined}
        <div class="invalid-feedback d-block" id="roster-{list}-left-error">{leftError}</div>
      {/if}
    {/if}
  </ModalBody>
  <ModalFooter>
    {#if leaving !== undefined}
      <Button color="danger" id="btn-confirm-remove-{list}" aria-busy={busy !== undefined} onclick={remove}>
        {busy !== undefined
          ? 'Removing'
          : isSelf(leaving.uid)
            ? `Leave ${leavingWhat}`
            : `Remove ${nameOf(leaving.uid)}`}
      </Button>
    {/if}
    <Button color="secondary" onclick={closeAsk}>Cancel</Button>
  </ModalFooter>
</Modal>
