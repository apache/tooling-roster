<script lang="ts">
  // A committer on the PMC, leaving the committers, chooses whether they leave the PMC too, in one write
  // (RosterMembers.svelte). Leaving it too is offered only where the roster would take it: `whyNot` says why not.
  interface Props {
    bodyName: string;
    /** why the roster would refuse leaving the PMC too, or undefined where it would take it */
    whyNot: string | undefined;
    pmcToo: boolean;
  }

  let { bodyName, whyNot, pmcToo = $bindable() }: Props = $props();
</script>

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
      disabled={whyNot !== undefined}
      aria-describedby="roster-pmc-leave-why" />
    <label class="form-check-label" for="roster-pmc-leave">Leave the PMC too</label>
    <div class="bat-roster-hint mt-0" id="roster-pmc-leave-why">
      {whyNot ?? `Your access to ${bodyName} ends.`}
    </div>
  </div>
</fieldset>
