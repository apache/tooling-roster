<script lang="ts">
  import { Alert, Button, Input, Label, Modal, ModalBody, ModalFooter, ModalHeader } from '@sveltestrap/sveltestrap';
  import PersonSearch from '@/js/components/roster/PersonSearch.svelte';
  import type { User } from '@/js/libs/accounts';
  import {
    holdingApi,
    optional,
    refusal,
    resignation,
    rosterChanged,
    today,
    type Details,
    type HoldingApi,
    type Named,
    type RosterBody,
    type RosterMay
  } from '@/js/libs/roster-record';

  // Who holds a body and what it says of itself, as the reader may change them once the roster is of
  // record: give up what one holds on it - a chair, an office, a seat on the board; appoint the chair of
  // one of the President's committees, for the President; change its description or site, for the
  // Secretary or its chair; record somebody else's resignation from their letter, for the Secretary. The
  // roster answers what may be offered (`may`); before the flip it offers none of it, and this draws
  // nothing. Every change is read back, and announced for the rest of the page.
  interface Props {
    recordId: string;
    bodyName: string;
    api?: HoldingApi;
    /** reads the page again, whose General card the server drew with what a change has just changed */
    reload?: () => void;
  }

  let { recordId, bodyName, api = holdingApi, reload = () => window.location.reload() }: Props = $props();

  // what a change said, kept across the reading of the page again that shows it in the General card
  const said = $derived(`bat:roster-said:${recordId}`);

  let body: RosterBody | undefined = $state(undefined);
  let may: RosterMay | undefined = $state(undefined);
  let loadError: string | undefined = $state(undefined);
  let actionError: string | undefined = $state(undefined);
  let done: string | undefined = $state(undefined);
  let busy = $state(false);
  // who the Secretary may record as having resigned, by the name BAT shows - kept after it is done, for
  // the dialog that is closing
  let resigner: Named = $state({ uid: '', name: '' });
  let reads = 0;

  const offered = $derived.by(() => {
    const allowed: RosterMay | undefined = may;
    return (
      allowed !== undefined &&
      (allowed.resign || allowed.appoint_chair || allowed.details || allowed.record_resignation !== null)
    );
  });

  // the name is for the reader's eye: where it cannot be had, the uid still says who it is
  const named = async (uid: string | null): Promise<Named | undefined> => {
    if (uid === null) {
      return undefined;
    }
    const found = await optional<Named[]>(() => api.named([uid]));
    return { uid, name: found?.[0]?.name ?? uid };
  };

  const load = async () => {
    const read = ++reads;
    try {
      const [bodyResponse, mayResponse] = await Promise.all([api.body(recordId), api.may(recordId)]);
      if (read !== reads) {
        return;
      }
      // nothing is offered without both answers; the page says who holds the body without this
      if (!bodyResponse.ok || !mayResponse.ok) {
        const failed = bodyResponse.ok ? mayResponse : bodyResponse;
        // read before the guard is asked again: a newer read may have answered while it was read
        const refused = await refusal(failed);
        if (read === reads) {
          loadError = `Could not read what you may change on ${bodyName}: ${refused}`;
        }
        return;
      }
      const nextBody = (await bodyResponse.json()) as RosterBody;
      const nextMay = (await mayResponse.json()) as RosterMay;
      const nextResigner = await named(nextMay.record_resignation);
      if (read === reads) {
        body = nextBody;
        may = nextMay;
        resigner = nextResigner ?? resigner;
        loadError = undefined;
      }
    } catch (e) {
      if (read === reads) {
        loadError = `Could not read what you may change on ${bodyName}: ${e}`;
      }
    }
  };

  $effect(() => {
    void load();
  });

  $effect(() => {
    try {
      const before = sessionStorage.getItem(said);
      if (before !== null) {
        sessionStorage.removeItem(said);
        done = before;
      }
    } catch {
      // nothing was kept, and nothing is said
    }
  });

  /** One change: made, said, read back, and announced - or refused, in the roster's words. */
  const change = async (making: () => Promise<Response>, saying: string, failing: string): Promise<boolean> => {
    if (busy) {
      return false;
    }
    busy = true;
    actionError = undefined;
    done = undefined;
    let made = false;
    try {
      const response = await making();
      if (response.ok) {
        made = true;
        done = saying;
        rosterChanged(recordId);
        try {
          sessionStorage.setItem(said, saying);
        } catch {
          // the change is made all the same; the card says it, and only this line goes unsaid
        }
        reload();
      } else {
        actionError = `${failing}: ${await refusal(response)}`;
      }
    } catch (e) {
      actionError = `${failing}: ${e}`;
    }
    await load();
    // after the read, so nothing it has just changed is offered again in between
    busy = false;
    return made;
  };

  // --- resigning ----------------------------------------------------------------------------------

  let resigning = $state(false);
  let left = $state(today());
  const giving = $derived.by(() => {
    const held: RosterBody | undefined = body;
    return held === undefined ? '' : resignation(held.kind, bodyName);
  });

  const resign = async () => {
    if (
      await change(
        () => api.resign(recordId, left),
        `${giving}: done.`,
        `Could not ${giving.charAt(0).toLowerCase()}${giving.slice(1)}`
      )
    ) {
      resigning = false;
    }
  };

  // --- recording somebody else's resignation ---------------------------------------------------------

  let recording = $state(false);
  let recordedLeft = $state(today());
  const vacated = $derived.by(() => {
    const held: RosterBody | undefined = body;
    return held?.kind.endsWith('office') ? `the office of ${bodyName}` : `the chair of ${bodyName}`;
  });

  const record = async () => {
    const { uid, name } = resigner;
    // the day is the letter's, so it is not taken to be today where it was left out
    if (recordedLeft === '') {
      actionError = `Give the day ${name} left, as their letter says.`;
      return;
    }
    if (
      await change(
        () => api.resign(recordId, recordedLeft, uid),
        `Resignation recorded: ${name} no longer holds ${vacated}.`,
        `Could not record ${name}'s resignation`
      )
    ) {
      recording = false;
    }
  };

  // --- appointing the chair -----------------------------------------------------------------------

  let searchBox: PersonSearch | undefined = $state(undefined);
  let chosen: User | undefined = $state(undefined);
  let appointError: string | undefined = $state(undefined);

  const displayName = (user: User) => user.publicName ?? user.uid;

  $effect(() => {
    if (chosen !== undefined) {
      appointError = undefined;
    }
  });

  const appoint = async (event: SubmitEvent) => {
    event.preventDefault();
    if (chosen === undefined) {
      appointError = 'Choose who to appoint from the names the search offers.';
      return;
    }
    const person = chosen;
    if (
      await change(
        () => api.appointChair(recordId, person.uid),
        `Chair appointed: ${displayName(person)}.`,
        `Could not appoint ${displayName(person)}`
      )
    ) {
      searchBox?.clear();
    }
  };

  // --- the details --------------------------------------------------------------------------------

  let editing = $state(false);
  let description = $state('');
  let site = $state('');

  const edit = () => {
    description = body?.description ?? '';
    site = body?.site ?? '';
    actionError = undefined;
    editing = true;
  };

  // each detail as the dialog holds it, the roster holds it, and the dialog names it
  const fields = (): [keyof Details, string, string | undefined, string][] => [
    ['description', description.trim(), body?.description, 'description'],
    ['site', site.trim(), body?.site, 'website']
  ];

  const save = async () => {
    // nothing left empty that held something: the write refuses an empty field rather than write it into
    // committee-info.yaml, and leaving it out keeps what is there, which is not what was asked
    const emptied = fields()
      .filter(([, now, held]) => now === '' && held)
      .map(([, , , named]) => named);
    if (emptied.length > 0) {
      actionError = `A ${emptied.join(' or ')} cannot be taken away here: write a new one, or Cancel.`;
      return;
    }
    // only what was changed, trimmed: the write sets every field it is sent
    const changed: Details = Object.fromEntries(
      fields()
        .filter(([, now, held]) => now !== '' && now !== (held ?? ''))
        .map(([key, now]) => [key, now])
    );
    if (Object.keys(changed).length === 0) {
      editing = false;
      done = 'Nothing was changed.';
      return;
    }
    if (await change(() => api.details(recordId, changed), 'Details saved.', 'Could not save the details')) {
      editing = false;
    }
  };
</script>

<!-- not an alarm: most readers may change nothing here, and the page says who holds the body without it -->
{#if loadError !== undefined}
  <p class="bat-roster-hint d-flex align-items-center gap-2 mb-0">
    {loadError}
    <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
  </p>
{/if}

<!-- outside what is offered: a resignation takes away what was offered, and its result stays said -->
{#if actionError !== undefined && !resigning && !recording && !editing}
  <Alert color="danger" class="p-2"><p class="mb-0">{actionError}</p></Alert>
{/if}
<p class="bat-roster-done" role="status">{done ?? ''}</p>

{#if offered && may !== undefined}
  <div class="bat-roster-holding">
    {#if may.appoint_chair}
      <form class="bat-roster-add" onsubmit={appoint} novalidate>
        <PersonSearch
          bind:this={searchBox}
          bind:chosen
          id="roster-appoint-who"
          label="Appoint the chair of {bodyName}"
          hint="The President appoints the chair of a President's committee. Search by name or uid, then choose."
          error={appointError}
          fetchUsers={api.fetchUsers} />
        <div>
          <Button color="secondary" type="submit" id="btn-appoint-chair" aria-busy={busy}>
            {busy ? 'Appointing' : 'Appoint chair'}
          </Button>
        </div>
      </form>
    {/if}

    <div class="bat-roster-holding-actions">
      {#if may.details}
        <Button color="secondary" outline id="btn-edit-details" onclick={edit}>Edit details</Button>
      {/if}
      {#if may.resign}
        <Button
          color="danger"
          outline
          id="btn-resign"
          onclick={() => ((resigning = true), (left = today()), (actionError = undefined))}>
          {giving}
        </Button>
      {/if}
      {#if may.record_resignation !== null}
        <Button
          color="danger"
          outline
          id="btn-record-resignation"
          onclick={() => ((recording = true), (recordedLeft = today()), (actionError = undefined))}>
          Record {resigner.name}'s resignation
        </Button>
      {/if}
    </div>
  </div>
{/if}

<Modal isOpen={resigning} toggle={() => (resigning = busy)}>
  <ModalHeader>{giving}</ModalHeader>
  <ModalBody>
    {#if actionError !== undefined}
      <Alert color="danger" class="p-2"><p class="mb-0">{actionError}</p></Alert>
    {/if}
    <p>
      You give up what you hold on {bodyName}, on the day below. A chair or an office is left vacant until it is filled
      again.
    </p>
    <Label for="roster-resign-left">Left</Label>
    <Input id="roster-resign-left" type="date" max={today()} bind:value={left} />
  </ModalBody>
  <ModalFooter>
    <Button color="danger" id="btn-confirm-resign" aria-busy={busy} onclick={resign}>
      {busy ? 'Resigning' : giving}
    </Button>
    <Button color="secondary" onclick={() => (resigning = busy)}>Cancel</Button>
  </ModalFooter>
</Modal>

<Modal isOpen={recording} toggle={() => (recording = busy)}>
  <ModalHeader>Record {resigner.name}'s resignation</ModalHeader>
  <ModalBody>
    {#if actionError !== undefined}
      <Alert color="danger" class="p-2"><p class="mb-0">{actionError}</p></Alert>
    {/if}
    <p>
      {resigner.name} ({resigner.uid}) gives up {vacated}, as their letter says, on the day below. It is left vacant
      until it is filled again.
    </p>
    <Label for="roster-record-left">Left</Label>
    <Input id="roster-record-left" type="date" max={today()} bind:value={recordedLeft} />
  </ModalBody>
  <ModalFooter>
    <Button color="danger" id="btn-confirm-record-resignation" aria-busy={busy} onclick={record}>
      {busy ? 'Recording' : 'Record resignation'}
    </Button>
    <Button color="secondary" onclick={() => (recording = busy)}>Cancel</Button>
  </ModalFooter>
</Modal>

<Modal isOpen={editing} toggle={() => (editing = busy)}>
  <ModalHeader>Edit details</ModalHeader>
  <ModalBody>
    {#if actionError !== undefined}
      <Alert color="danger" class="p-2"><p class="mb-0">{actionError}</p></Alert>
    {/if}
    <Label for="roster-details-description">Description</Label>
    <Input id="roster-details-description" type="textarea" rows={3} bind:value={description} />
    <Label for="roster-details-site" class="mt-3">Website</Label>
    <Input id="roster-details-site" type="url" bind:value={site} />
    <div class="bat-roster-hint">The roster writes it into committee-info.yaml as it saves it.</div>
  </ModalBody>
  <ModalFooter>
    <Button color="primary" id="btn-save-details" aria-busy={busy} onclick={save}>
      {busy ? 'Saving' : 'Save details'}
    </Button>
    <Button color="secondary" onclick={() => (editing = busy)}>Cancel</Button>
  </ModalFooter>
</Modal>
