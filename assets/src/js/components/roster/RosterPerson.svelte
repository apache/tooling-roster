<script lang="ts">
  import { Alert, Button } from '@sveltestrap/sveltestrap';
  import { refusal } from '@/js/libs/roster-record';
  import {
    isAdvisory,
    onNothing,
    personApi,
    since,
    summary,
    type Memberships,
    type PersonApi,
    type Seat,
    type Sitting
  } from '@/js/libs/roster-person';

  // What the roster records of one person now, said in a sentence and then body by body, and beside it where
  // the directory shows their LDAP groups - on a page of its own, since the directory runs apart. BAT's island
  // (apache/tooling-agenda), as it draws where the directory runs apart. The roster answers by uid; the name the
  // page says them by is the server's: the directory's, or committee-info's, and the uid where neither has one.
  interface Props {
    uid: string;
    /** the name the page names them by, where there is one */
    name?: string;
    /** where the roster shows each body, by the record's id; a body with none is named without a link */
    pages: Record<string, string>;
    api?: PersonApi;
    /** where the directory's pages of people are, the uid appended, where the roster knows it */
    directoryPeople?: string;
  }

  let { uid, name = '', pages, api = personApi, directoryPeople }: Props = $props();

  let memberships: Memberships | undefined = $state(undefined);
  /** why the roster's answer could not be had; whose it was is said by the name the page has */
  let loadError: string | undefined = $state(undefined);
  let reads = 0;

  const said = $derived(name || uid);
  const lead = $derived(memberships === undefined ? undefined : summary(memberships, said));
  const seats = $derived.by(() => {
    const held: Memberships | undefined = memberships;
    return held === undefined ? 0 : (held.director !== null ? 1 : 0) + held.offices.length;
  });
  const chairs = (rows: Sitting[]) => rows.filter((r) => r.chair).length;
  const counted = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

  const load = async () => {
    const read = ++reads;
    try {
      const response = await api.memberships(uid);
      if (read !== reads) {
        return;
      }
      if (!response.ok) {
        // read before the guard is asked again: a newer read may have answered while it was read
        const refused = await refusal(response);
        if (read === reads) {
          loadError = refused;
        }
        return;
      }
      const next = (await response.json()) as Memberships;
      if (read === reads) {
        memberships = next;
        loadError = undefined;
      }
    } catch (e) {
      if (read === reads) {
        loadError = String(e);
      }
    }
  };

  $effect(() => {
    void load();
  });
</script>

{#snippet body(seat: Seat)}
  {#if pages[seat.id] !== undefined}<a href={pages[seat.id]}>{seat.name}</a>{:else}{seat.name}{/if}
{/snippet}

{#snippet day(joined: string | null)}
  <td class="bat-roster-day">
    {#if since(joined) !== undefined}{since(joined)}{:else}<span class="text-muted">—</span>{/if}
  </td>
{/snippet}

{#snippet sittings(id: string, title: string, rows: Sitting[], column: string, count: string)}
  <section class="card" {id} aria-labelledby="{id}-title">
    <div class="card-header">
      <h2 class="card-title fs-4 mb-2" id="{id}-title">{title}</h2>
      <p class="small text-muted mb-0">{count} · in name order</p>
    </div>
    <div class="card-body">
      <div class="table-scroll">
        <table class="table align-middle">
          <thead>
            <tr>
              <th scope="col">{column}</th>
              <th scope="col">Since</th>
              {#if chairs(rows) > 0}<th scope="col">Role</th>{/if}
            </tr>
          </thead>
          <tbody>
            {#each rows as row (row.id)}
              <tr>
                <td>
                  {#if isAdvisory(row)}Advisory committee of {@render body(row)}{:else}{@render body(row)}{/if}
                </td>
                {@render day(row.joined)}
                {#if chairs(rows) > 0}
                  <td>
                    {#if row.chair}<span class="bat-office">Chair</span>{/if}
                  </td>
                {/if}
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
  </section>
{/snippet}

<div class="bat-roster-person" aria-busy={memberships === undefined && loadError === undefined}>
  <!-- the sentence, the empty state and a failure are columns of the same row as the cards, so that each
       starts where the cards do at every width rather than at the row's own edge -->
  <div class="row gy-3">
    {#if loadError !== undefined}
      <div class="col-12">
        <Alert color="danger" class="p-2 mb-0 d-flex justify-content-between align-items-center gap-2">
          <p class="mb-0">Could not read what the roster records of {said}: {loadError}</p>
          <Button color="secondary" outline size="sm" onclick={() => void load()}>Retry</Button>
        </Alert>
      </div>
    {/if}

    {#if memberships !== undefined && lead !== undefined}
      <div class="col-12">
        <p class="bat-roster-person-lead mb-0" id="roster-person-summary">{lead}</p>
      </div>
    {:else if memberships !== undefined && onNothing(memberships)}
      <div class="col-12">
        <div class="bat-empty" id="roster-person-empty">
          <b>{said} is on nothing the roster records now</b>
          A PMC adds its committers on its committee's page, and the board's decisions seat directors, appoint officers and
          make PMCs. What somebody was on before is in each body's history.
        </div>
      </div>
    {/if}

    <div class="col-12 col-xl-8">
      <div class="d-grid gap-3">
        {#if memberships !== undefined && seats > 0}
          <section class="card" id="roster-person-offices" aria-labelledby="roster-person-offices-title">
            <div class="card-header">
              <h2 class="card-title fs-4 mb-2" id="roster-person-offices-title">Board and offices</h2>
              <p class="small text-muted mb-0">{counted(seats, 'seat', 'seats')}</p>
            </div>
            <div class="card-body">
              <div class="table-scroll">
                <table class="table align-middle">
                  <thead>
                    <tr>
                      <th scope="col">Seat</th>
                      <th scope="col">Since</th>
                    </tr>
                  </thead>
                  <tbody>
                    {#if memberships.director !== null}
                      <tr>
                        <td>
                          Director, {@render body({ id: 'board', name: 'Board of Directors', kind: 'board' })}
                        </td>
                        {@render day(memberships.director.joined)}
                      </tr>
                    {/if}
                    {#each memberships.offices as office (office.id)}
                      <tr>
                        <td>{@render body(office)}</td>
                        <!-- the record keeps who holds an office, and not since when -->
                        {@render day(null)}
                      </tr>
                    {/each}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        {/if}

        {#if memberships !== undefined && memberships.pmcs.length > 0}
          {@const n = memberships.pmcs.length}
          {@render sittings(
            'roster-person-pmcs',
            'PMCs',
            memberships.pmcs,
            'PMC',
            chairs(memberships.pmcs) > 0
              ? `${counted(n, 'PMC', 'PMCs')} · chairs ${chairs(memberships.pmcs)}`
              : counted(n, 'PMC', 'PMCs')
          )}
        {/if}

        {#if memberships !== undefined && memberships.committees.length > 0}
          {@render sittings(
            'roster-person-committees',
            'Committees',
            memberships.committees,
            'Committee',
            counted(memberships.committees.length, 'committee', 'committees')
          )}
        {/if}

        {#if memberships !== undefined && memberships.committers.length > 0}
          <section class="card" id="roster-person-committers" aria-labelledby="roster-person-committers-title">
            <div class="card-header">
              <h2 class="card-title fs-4 mb-2" id="roster-person-committers-title">Committer on</h2>
              <p class="small text-muted mb-0">
                {counted(memberships.committers.length, 'project', 'projects')} · in name order
              </p>
            </div>
            <div class="card-body">
              <div class="table-scroll">
                <table class="table align-middle">
                  <thead>
                    <tr>
                      <th scope="col">Project</th>
                      <th scope="col">Since</th>
                    </tr>
                  </thead>
                  <tbody>
                    {#each memberships.committers as project (project.id)}
                      <tr>
                        <td>{@render body(project)}</td>
                        {@render day(project.joined)}
                      </tr>
                    {/each}
                  </tbody>
                </table>
              </div>
            </div>
          </section>
        {/if}
      </div>
    </div>

    <div class="col-12 col-xl-4">
      <section class="card" id="roster-person-ldap" aria-labelledby="roster-person-ldap-title">
        <div class="card-header">
          <h2 class="card-title fs-4 mb-2" id="roster-person-ldap-title">In LDAP</h2>
          <p class="small text-muted mb-0">As the directory reads them</p>
        </div>
        <div class="card-body">
          <p class="mb-0" id="roster-person-ldap-apart">
            The directory shows the account's groups on its own page of the person{#if directoryPeople}:
              <a href="{directoryPeople}{encodeURIComponent(uid)}" rel="noopener">
                {uid} in the directory
                <i class="bi bi-box-arrow-up-right bat-check-away" aria-hidden="true"></i>
              </a>{/if}.
          </p>
        </div>
      </section>
    </div>
  </div>
</div>

<style>
  /* The record said aloud: the one sentence a reader came for, at the section size and the prose
     measure, before the tables that say it body by body. */
  .bat-roster-person-lead {
    font-size: var(--bat-text-section);
    line-height: 1.45;
    max-width: 60ch;
    color: var(--bat-ink);
  }
</style>
