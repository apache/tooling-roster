import { mount } from 'svelte';

import RosterHistory from '@/js/components/roster/RosterHistory.svelte';
import RosterHolding from '@/js/components/roster/RosterHolding.svelte';
import RosterInvitations from '@/js/components/roster/RosterInvitations.svelte';
import RosterMembers from '@/js/components/roster/RosterMembers.svelte';
import { circleOn } from '@/js/libs/roster-record';

// A body's page (body.html): the server draws its facts, and each island asks the roster's routes for what it
// draws - who is on its lists, its invitations, its history, and what the reader may change about who holds it.
// Each island where the page has a place for it.
const page = document.getElementById('body-page');
const recordId = page?.dataset.recordId;
const bodyName = page?.dataset.recordName ?? '';
// where readers reach BAT, whose pages of a board meeting the history links to, where the page knows it
const agendaAt = page?.dataset.agendaAt || undefined;

if (recordId !== undefined) {
  const members = document.getElementById('roster-pmc');
  if (members !== null) {
    mount(RosterMembers, {
      target: members,
      props: { recordId, bodyName, list: 'pmc', committee: circleOn(members.dataset.committee) }
    });
  }

  const committers = document.getElementById('roster-committers');
  if (committers !== null) {
    mount(RosterMembers, { target: committers, props: { recordId, bodyName, list: 'committers', committee: 'PMC' } });
  }

  // drawn by the island only for whoever may invite
  const invitations = document.getElementById('roster-invitations');
  if (invitations !== null) {
    mount(RosterInvitations, { target: invitations, props: { recordId, bodyName } });
  }

  const history = document.getElementById('roster-history');
  if (history !== null) {
    mount(RosterHistory, { target: history, props: { recordId, bodyName, agendaAt } });
  }

  const holding = document.getElementById('roster-holding');
  if (holding !== null) {
    mount(RosterHolding, { target: holding, props: { recordId, bodyName } });
  }
}
