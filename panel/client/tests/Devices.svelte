<script lang="ts">
  import { detail } from '../src/shell/runtime.ts'
  import RoomBank from '../src/views/RoomBank.svelte'
  import DeviceDetail from '../src/views/DeviceDetail.svelte'
  import type { RoomControls } from '../src/core/device-controls.ts'
  import type { Entry } from '../src/core/view-model.ts'

  let { entries, controls }: { entries: readonly Entry[]; controls: RoomControls } = $props()
  const focused = $derived(entries.find(e => e.key === $detail?.key))
</script>

<section class="room" data-room="kitchen-dining">
  {#if focused}
    <div class="detail">
      <div class="line">
        <button type="button" class="chip" data-testid="back" onclick={() => detail.set(null)}>Back to room</button>
        <h1>{focused.label}</h1>
      </div>
      <div class="device-sheet"><DeviceDetail entry={focused} {controls} /></div>
    </div>
  {/if}
  <div class="banks curated" inert={!!focused}>
    <RoomBank section={{ id: 'overview', label: 'Lights and fans', entries }} curated {controls} />
  </div>
</section>
