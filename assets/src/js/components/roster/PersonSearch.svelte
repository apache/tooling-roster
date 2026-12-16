<script lang="ts">
  import { Input, Label } from '@sveltestrap/sveltestrap';
  import { searchUsers } from '@/js/components/user-search';
  import type { User } from '@/js/libs/accounts';

  // Choosing a person by name or uid, for a roster change that names one: a field, the names the search
  // offers under it as buttons, and whom was chosen. Only the newest search's answer is offered, and
  // none once somebody is chosen - a slower answer to an earlier search would otherwise reopen the
  // list under a field that already says who.
  interface Props {
    id: string;
    label: string;
    hint: string;
    error?: string;
    chosen?: User;
    /** uids the search is not to offer: somebody already on the list being added to */
    exclude?: string[];
    fetchUsers: (term: string) => Promise<Response>;
  }

  let { id, label, hint, error, chosen = $bindable(), exclude = [], fetchUsers }: Props = $props();

  let term = $state('');
  let found: User[] = $state([]);
  let searches = 0;

  const displayName = (user: User) => user.publicName ?? user.uid;

  /** Empty the field, after the change it named was made. */
  export function clear() {
    searches++;
    term = '';
    found = [];
    chosen = undefined;
  }

  const search = () => {
    const asked = ++searches;
    chosen = undefined;
    if (term.trim().length < 2) {
      found = [];
      return;
    }
    searchUsers({ fetchUsers }, term.trim())
      .then((users) => {
        if (asked === searches) {
          const left = new Set(exclude);
          found = users.filter((user) => !left.has(user.uid)).slice(0, 8);
        }
      })
      .catch(() => {
        if (asked === searches) {
          found = [];
        }
      });
  };

  const choose = (user: User) => {
    searches++;
    chosen = user;
    term = `${displayName(user)} (${user.uid})`;
    found = [];
  };
</script>

<div>
  <Label for={id}>{label}</Label>
  <Input
    {id}
    type="search"
    autocomplete="off"
    bind:value={term}
    oninput={search}
    aria-describedby="{id}-hint{error !== undefined ? ` ${id}-error` : ''}"
    aria-invalid={error !== undefined} />
  <div class="bat-roster-hint" id="{id}-hint">{hint}</div>
  {#if error !== undefined}
    <div class="invalid-feedback d-block" id="{id}-error">{error}</div>
  {/if}
  {#if found.length > 0}
    <ul class="bat-roster-found" aria-label="People matching the search">
      {#each found as user (user.uid)}
        <li class="bat-roster-found-item">
          <button type="button" id="{id}-choose-{user.uid}" onclick={() => choose(user)}>
            <span class="bat-person-name">{displayName(user)}</span>
            <span class="bat-person-uid">{user.uid}</span>
          </button>
        </li>
      {/each}
    </ul>
  {/if}
</div>
