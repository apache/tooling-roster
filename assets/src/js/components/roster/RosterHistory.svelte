<script lang="ts">
  import { Alert, Button } from '@sveltestrap/sveltestrap';
  import { formatInLocalTimeZone } from '@/js/date';
  import {
    historyApi,
    optional,
    refusal,
    onRosterChanged,
    type HistoryApi,
    type Named,
    type RosterEvent
  } from '@/js/libs/roster-record';

  // What changed on a body, newest first, and on what authority: a board decision, with the meeting
  // that made it; a change made through BAT, with who made it; or committee-info.txt read again - the
  // roster's first reading, or an edit made round the roster, by Whimsy or by hand. The roster writes
  // each change as a sentence, and it is shown as written.
  interface Props {
    recordId: string;
    bodyName: string;
    /** where readers reach BAT, whose page of a board meeting a decision links to; none, and it is not linked */
    agendaAt?: string;
    api?: HistoryApi;
  }

  let { recordId, bodyName, agendaAt, api = historyApi }: Props = $props();

  // a long history is shown from its newest end; the rest is one press away
  const SHOWN = 50;

  let events: RosterEvent[] | undefined = $state(undefined);
  let names: Record<string, string> = $state({});
  let loadError: string | undefined = $state(undefined);
  let all = $state(false);
  let reads = 0;

  const shown = $derived.by(() => {
    const held: RosterEvent[] = events ?? [];
    return all ? held : held.slice(0, SHOWN);
  });

  const load = async () => {
    const read = ++reads;
    try {
      const response = await api.events(recordId);
      if (read !== reads) {
        return;
      }
      if (!response.ok) {
        // read before the guard is asked again: a newer read may have answered while it was read
        const refused = await refusal(response);
        if (read === reads) {
          loadError = `Could not read the history of ${bodyName}: ${refused}`;
        }
        return;
      }
      const next = (await response.json()) as RosterEvent[];
      const unnamed = [...new Set(next.map((e) => e.by).filter((uid): uid is string => uid !== null))];
      // a name that cannot be had leaves the uid, and the history is shown all the same
      const named = unnamed.length > 0 ? ((await optional<Named[]>(() => api.named(unnamed))) ?? []) : [];
      if (read === reads) {
        for (const person of named) {
          names[person.uid] = person.name;
        }
        events = next;
        loadError = undefined;
      }
    } catch (e) {
      if (read === reads) {
        loadError = `Could not read the history of ${bodyName}: ${e}`;
      }
    }
  };

  $effect(() => {
    void load();
  });

  // a change made elsewhere on the page - the committers, the PMC - is a change to this history too
  $effect(() => onRosterChanged(recordId, () => void load()));
</script>

<div aria-busy={events === undefined && loadError === undefined}>
  {#if loadError !== undefined}
    <Alert color="danger" class="p-2 d-flex justify-content-between align-items-center gap-2">
      <p class="mb-0">{loadError}</p>
      <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
    </Alert>
  {/if}

  {#if events !== undefined && events.length === 0}
    <div class="bat-empty">
      <b>No changes recorded</b>
      Each change to {bodyName} is listed here from the day the roster began: a board decision, a change made on this page,
      or an edit read back from committee-info.txt.
    </div>
  {:else if events !== undefined}
    <div class="table-scroll">
      <table class="table" id="roster-history-table">
        <thead>
          <tr>
            <th scope="col">Recorded</th>
            <th scope="col">Change</th>
            <th scope="col">From</th>
          </tr>
        </thead>
        <tbody>
          {#each shown as event, index (`${event.at}-${index}`)}
            <tr>
              <td class="bat-roster-day"><time datetime={event.at}>{formatInLocalTimeZone(event.at)}</time></td>
              <td>{event.summary}</td>
              <td>
                {#if event.source === 'feed' && event.meeting !== null}
                  Board meeting {#if agendaAt}<a href="{agendaAt}/meetings/{event.meeting}" rel="noopener">
                      {event.meeting}
                      <i class="bi bi-box-arrow-up-right bat-check-away" aria-hidden="true"></i>
                    </a>{:else}{event.meeting}{/if}
                {:else if event.source === 'feed'}
                  A board decision
                {:else if event.source === 'api' && event.by !== null}
                  <a href="/people/{event.by}">{names[event.by] ?? event.by}</a>
                  {#if event.vote}, on <a href={event.vote} rel="noopener noreferrer">the PMC's vote</a>{/if}
                {:else if event.source === 'seed'}
                  committee-info.txt
                {:else if event.source === 'import'}
                  An import
                {:else}
                  {event.source}
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    {#if !all && events.length > SHOWN}
      <Button color="link" class="px-0" id="btn-roster-history-all" onclick={() => (all = true)}>
        Show all {events.length} changes
      </Button>
    {/if}
  {/if}
</div>
