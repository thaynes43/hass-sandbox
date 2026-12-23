<script lang="ts">
  import { detail } from '../src/shell/runtime.ts'
  import Icon from '../src/shell/Icon.svelte'
  import RoomBank from '../src/views/RoomBank.svelte'
  import DeviceDetail from '../src/views/DeviceDetail.svelte'
  import { planRoom } from '../src/core/room-plan.ts'
  import { tilting } from '../src/core/tilting.ts'
  import type { DeviceControls } from '../src/core/device-controls.ts'
  import type { Entry } from '../src/core/view-model.ts'

  let { entries, controls }: { entries: readonly Entry[]; controls: DeviceControls } = $props()
  const section = $derived({ id: 'overview', label: 'Lights and fans', entries })
  const plan = $derived(planRoom('kitchen-dining', [section], 500, tilting))
  const focused = $derived(entries.find(e => e.key === $detail?.key))
</script>

<!-- The tiles take their width from the room, so it needs the app's own: `main` places it, and Room.svelte's
     style makes an arranged bank a block. -->
<main>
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
    <div class="banks curated" style:--snap-step="{plan.step}px" style:--head="{plan.head}px" inert={!!focused}>
      <RoomBank {section} plan={plan.bands[0][0][0]} {controls} />
    </div>
  </section>
</main>

<style>
  main { height: 100vh; }
  .room .banks.curated { display: block; }
</style>
