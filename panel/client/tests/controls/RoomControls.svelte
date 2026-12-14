<script lang="ts">
  import RoomControl from './RoomControl.svelte'
  import { CONTROL_KINDS, ROOM_VIEW_ID, type ControlSession } from './room-control.ts'

  // One of each control over one injected session (OP1178). Test-mounted only.
  let {
    session,
    capabilities,
    viewId = ROOM_VIEW_ID,
  }: {
    session: ControlSession
    capabilities: readonly string[]
    viewId?: string
  } = $props()
</script>

<section class="controls" data-testid="room-controls" data-view={viewId} aria-label="Room controls">
  {#each CONTROL_KINDS as kind (kind)}
    <RoomControl {session} {kind} {capabilities} {viewId} />
  {/each}
</section>

<style>
  .controls {
    display: grid;
    grid-template: minmax(0, 1fr) / repeat(4, minmax(0, 1fr));
    gap: var(--gap);
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
  }
</style>
