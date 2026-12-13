<script lang="ts">
  import { hrefFor } from '../core/router.ts'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { featureLoader } from '../shell/registry.ts'
  import { route } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()
</script>

<section class="stack" data-view={slotId} aria-label={$route.label}>
  <div class="line">
    <h1>{$route.label}</h1>
    <a class="chip" href={hrefFor('rooms')}>All rooms</a>
  </div>
  <div class="grid">
    <div style:grid-column="span 6">
      <ModuleSlot slotId="{slotId}.lamp" label="Fixture lamp" load={featureLoader('fixture.lamp')} />
    </div>
  </div>
</section>
