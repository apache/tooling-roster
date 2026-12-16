import { mount } from 'svelte';

import RosterPerson from '@/js/components/roster/RosterPerson.svelte';

// A person's page (person.html): the server names them, and the island asks the roster's route what they are on.
const page = document.getElementById('person-page');
const uid = page?.dataset.uid;

if (page !== null && uid !== undefined) {
  mount(RosterPerson, {
    target: page,
    props: {
      uid,
      name: page.dataset.name ?? '',
      pages: JSON.parse(page.dataset.pages ?? '{}') as Record<string, string>,
      // where the directory shows a person's LDAP groups, where the roster knows it
      directoryPeople: page.dataset.directoryPeople || undefined
    }
  });
}
