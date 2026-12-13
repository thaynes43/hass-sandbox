<script lang="ts">
  import { EVERYDAY_LAYOUT } from '../core/layout.ts'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { featureLoader } from '../shell/registry.ts'
  import { slotOrder } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  const definitions = new Map(EVERYDAY_LAYOUT.slots.map((slot) => [slot.id, slot]))
  // The order is this display's saved preference. Instances are keyed by slot ID.
  const slots = $derived($slotOrder.flatMap((id) => definitions.get(id) ?? []))
</script>

<section class="grid" data-view={slotId} data-layout={EVERYDAY_LAYOUT.id} aria-label="Home">
  {#each slots as slot (slot.id)}
    <div style:grid-column="span {slot.span}">
      <ModuleSlot slotId={slot.id} label={slot.label} load={featureLoader(slot.featureId)} />
    </div>
  {/each}
</section>
