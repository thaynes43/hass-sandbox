<script lang="ts">
  import { EVERYDAY_LAYOUT } from '../core/layout.ts'
  import { showsReadings } from '../core/status.ts'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { featureLoader } from '../shell/registry.ts'
  import { arrange, detail, session, slotOrder, view } from '../shell/runtime.ts'
  import Detail from './Detail.svelte'
  import StatePane from './StatePane.svelte'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const load = featureLoader('home.group')
  const labels = new Map([...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].map((slot) => [slot.id, slot.label]))
  // The first eight places are the wide area, the rest the right lane.
  const WIDE = 8

  // Only the Home model is shown here. A snapshot for another view never is.
  const shown = $derived($view.viewId === 'home' && showsReadings($live, 'home'))
</script>

<section
  class="home"
  class:arranging={$arrange.on}
  data-view={slotId}
  data-layout={EVERYDAY_LAYOUT.id}
  data-testid="panel-home"
  aria-label="Home"
>
  {#if !shown}
    <StatePane label="Home" />
  {:else if $detail}
    <Detail />
  {:else}
    <div class="wide">
      {#each $slotOrder.slice(0, WIDE) as id, place (id)}
        <div class="place p{place}" data-place={place}>
          <ModuleSlot slotId="home.{id}" label={labels.get(id) ?? id} {load} />
        </div>
      {/each}
    </div>
    <div class="lane keep">
      {#each EVERYDAY_LAYOUT.fixed as slot (slot.id)}
        <div class="place" data-place="fixed">
          <ModuleSlot slotId="home.{slot.id}" label={slot.label} {load} />
        </div>
      {/each}
    </div>
    <div class="lane free">
      {#each $slotOrder.slice(WIDE) as id, index (id)}
        <div class="place" data-place={WIDE + index}>
          <ModuleSlot slotId="home.{id}" label={labels.get(id) ?? id} {load} />
        </div>
      {/each}
    </div>
  {/if}
</section>
