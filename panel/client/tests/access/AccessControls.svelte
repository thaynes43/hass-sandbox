<script lang="ts">
  import AccessControl from './AccessControl.svelte'
  import { ACCESS_KINDS, ACCESS_VIEW_ID, type AccessSession } from './access-control.ts'

  // One lock and one garage door over one injected session (OP1184). Test-mounted only.
  let {
    session,
    capabilities,
    viewId = ACCESS_VIEW_ID,
  }: {
    session: AccessSession
    capabilities: readonly string[]
    viewId?: string
  } = $props()
</script>

<section class="controls" data-testid="access-controls" data-view={viewId} aria-label="Access controls">
  {#each ACCESS_KINDS as kind (kind)}
    <AccessControl {session} {kind} {capabilities} {viewId} />
  {/each}
</section>

<style>
  .controls {
    display: grid;
    grid-template: minmax(0, 1fr) / repeat(2, minmax(0, 1fr));
    gap: var(--gap);
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
  }
</style>
