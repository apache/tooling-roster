import { mount } from 'svelte';

import RosterReadbacks from '@/js/components/roster/RosterReadbacks.svelte';

// What the roster read back from committee-info (readbacks.html): the island asks the roster's route for the rows.
const page = document.getElementById('readbacks-page');

if (page !== null) {
  mount(RosterReadbacks, {
    target: page,
    props: {
      // where readers reach BAT, whose page of a board meeting a decision links to
      agendaAt: page.dataset.agendaAt || undefined
    }
  });
}
