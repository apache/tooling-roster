<script lang="ts">
  import { Alert, Button } from '@sveltestrap/sveltestrap';
  import { formatInLocalTimeZone } from '@/js/date';
  import { VACANT } from '@/js/libs/accounts';
  import { optional, refusal, type Named } from '@/js/libs/roster-record';
  import { readbacksApi, type Readback, type ReadbacksApi } from '@/js/libs/roster-readbacks';

  // The newest edits the roster read back from committee-info, newest first, each beside the board decision found
  // for it - the table BAT's directory page drew while the roster ran inside BAT.
  interface Props {
    /** where readers reach BAT, whose page of a board meeting a decision links to; none, and it is not linked */
    agendaAt?: string;
    api?: ReadbacksApi;
  }

  let { agendaAt, api = readbacksApi }: Props = $props();

  let rows: Readback[] | undefined = $state(undefined);
  let names: Record<string, string> = $state({});
  let loadError: string | undefined = $state(undefined);
  let reads = 0;

  const load = async () => {
    const read = ++reads;
    try {
      const response = await api.readbacks();
      if (read !== reads) {
        return;
      }
      if (!response.ok) {
        const refused = await refusal(response);
        // a newer reading may have answered while this one's refusal was read
        if (read === reads) {
          loadError = `Could not read what the roster read back: ${refused}`;
        }
        return;
      }
      const next = (await response.json()) as Readback[];
      const people = [
        ...new Set(
          next.flatMap((row) => [row.was, row.now]).filter((uid): uid is string => uid !== null && uid !== VACANT)
        )
      ];
      // a name that cannot be had leaves the uid, and the rows are shown all the same
      const named = people.length > 0 ? ((await optional<Named[]>(() => api.named(people))) ?? []) : [];
      if (read === reads) {
        for (const person of named) {
          names[person.uid] = person.name;
        }
        rows = next;
        loadError = undefined;
      }
    } catch (e) {
      if (read === reads) {
        loadError = `Could not read what the roster read back: ${e}`;
      }
    }
  };

  $effect(() => {
    void load();
  });
</script>

{#snippet person(uid: string | null)}
  {#if uid === null}
    nobody
  {:else if uid === VACANT}
    vacant
  {:else}
    <a href="/people/{uid}">{names[uid] ?? uid}</a>
  {/if}
{/snippet}

<div aria-busy={rows === undefined && loadError === undefined}>
  {#if loadError !== undefined}
    <Alert color="danger" class="p-2 d-flex justify-content-between align-items-center gap-2">
      <p class="mb-0">{loadError}</p>
      <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
    </Alert>
  {/if}

  {#if rows !== undefined && rows.length === 0}
    <div class="bat-empty">
      <b>No edits to check</b>
      A body established, ended or renamed, or a chair or an officer changed, in committee-info by hand or by Whimsy is listed
      here when the roster reads it back, with the board decision found for it.
    </div>
  {:else if rows !== undefined}
    <p class="bat-roster-hint mt-0">
      Only the board decides these. A resolution the apply set aside for you to carry out by hand has no decision on
      record until its minutes are published, so one without a decision may still have one.
    </p>
    <div class="table-scroll">
      <table class="table" id="roster-readbacks-table">
        <thead>
          <tr>
            <th scope="col">When</th>
            <th scope="col">Body</th>
            <th scope="col">Change</th>
            <th scope="col">Resolution</th>
          </tr>
        </thead>
        <tbody>
          {#each rows as row, index (`${row.at}-${index}`)}
            <tr>
              <td class="bat-roster-day"><time datetime={row.at}>{formatInLocalTimeZone(row.at)}</time></td>
              <td class="bat-roster-name">{row.bodyName}</td>
              <td>
                {#if row.now !== null}
                  {row.change === 'chair' ? 'Chair' : 'Holder'} changed from {@render person(row.was)} to
                  {@render person(row.now)}
                {:else}
                  {row.summary}
                {/if}
              </td>
              <td>
                {#if row.decisionTitle !== null}
                  {row.decisionTitle}
                  {#if row.decisionAgenda !== null}
                    <div class="bat-roster-hint">
                      Meeting of {#if agendaAt}<a href="{agendaAt}/meetings/{row.decisionAgenda}" rel="noopener">
                          {row.decisionAgenda}
                          <i class="bi bi-box-arrow-up-right bat-check-away" aria-hidden="true"></i>
                        </a>{:else}{row.decisionAgenda}{/if}
                    </div>
                  {/if}
                  {#if row.now !== null && !row.decisionSaysWho}
                    <div class="bat-roster-hint">It names nobody, so check it is this change.</div>
                  {/if}
                {:else if !row.checked}
                  <b>Not checked</b>
                  <div class="bat-roster-hint">The board's decisions could not be read when it was read back.</div>
                {:else}
                  <b>No resolution found</b>
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</div>
