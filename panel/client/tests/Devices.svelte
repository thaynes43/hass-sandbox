<script lang="ts">
  import { detail } from '../src/shell/runtime.ts'
  import Icon from '../src/shell/Icon.svelte'
  import RoomBank from '../src/views/RoomBank.svelte'
  import DeviceDetail from '../src/views/DeviceDetail.svelte'
  import type { DeviceControls } from '../src/core/device-controls.ts'
  import type { Entry } from '../src/core/view-model.ts'

  let { entries, controls }: { entries: readonly Entry[]; controls: DeviceControls } = $props()
  const focused = $derived(entries.find(e => e.key === $detail?.key))
</script>

<section class="room" data-room="kitchen-dining">
  {#if focused}
    <div class="detail">
      <div class="line">
        <button type="button" class="chip" data-testid="back" onclick={() => detail.set(null)}><Icon name="back" />Back to room</button>
        <h1 class="grow ell">Kitchen &amp; Dining</h1>
        <button type="button" class="chip icon close" aria-label="Close" onclick={() => detail.set(null)}>×</button>
      </div>
      <div class="device-sheet"><DeviceDetail entry={focused} {controls} /></div>
    </div>
  {/if}
  <div class="banks curated" inert={!!focused}>
    <RoomBank section={{ id: 'overview', label: 'Lights and fans', entries }} curated {controls} />
  </div>
</section>
