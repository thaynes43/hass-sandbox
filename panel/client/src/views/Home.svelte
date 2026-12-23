<script lang="ts">
  import { tick, untrack } from 'svelte'
  import { EVERYDAY_LAYOUT, leadingPlaces } from '../core/layout.ts'
  import { showsReadings } from '../core/status.ts'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { featureLoader } from '../shell/registry.ts'
  import { arrange, detail, homeHeld, homeView as view, route, session, slotOrder } from '../shell/runtime.ts'
  import StatePane from './StatePane.svelte'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const load = featureLoader('home.group')
  const labels = new Map([...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].map((slot) => [slot.id, slot.label]))
  // Places before the fixed groups: the first two columns. The rest follow them.
  const LEAD = leadingPlaces(EVERYDAY_LAYOUT)
  const fitOf = (place: number) => EVERYDAY_LAYOUT.places[place]?.fit ?? 'regular'

  // Only the Home model is shown here. A snapshot for another view never is.
  const ready = $derived(showsReadings($live, 'home') && $live.requestedViewId === 'home')
  const shown = $derived($view.viewId === 'home' && (!$live.denied) &&
    (showsReadings($live, 'home') || ($live.available && !$live.stale && $live.epoch !== null)))

  // The time switch changes the active group in place. Load once for the
  // whole visit and capture focus before the card becomes inert.
  const opening = $derived(shown && !!$detail && $route.kind === 'home' && ready)
  let Detail = $state.raw<typeof import('./Detail.svelte').default>()
  let failed = $state(false)
  $effect.pre(() => {
    if (!opening) return
    const opener = document.activeElement as globalThis.HTMLElement
    const epoch = untrack(() => $live.epoch)
    let active = true
    void import('./Detail.svelte').then(module => {
      if (!active) return
      // Never open controls for a session that replaced the one tapped.
      if (epoch !== $live.epoch) failed = true
      else Detail = module.default
    }, () => { if (active) failed = true })
    return () => {
      active = false
      Detail = undefined
      failed = false
      void tick().then(() => {
        if (opener?.isConnected && !opener.closest('[inert]')) opener.focus({ preventScroll: true })
      })
    }
  })
</script>

<section
  class="home"
  class:arranging={$arrange.on}
  class:held={$homeHeld}
  data-view={slotId}
  data-layout={EVERYDAY_LAYOUT.id}
  data-testid="panel-home"
  aria-label="Home"
>
  {#if !shown}
    {#if $route.kind === 'home'}<StatePane label="Home" />{/if}
  {:else}
    {#if opening}
      {#if Detail}
        <Detail />
      {:else}
        <div class="detail wait">
          <div class="line">
            <button type="button" class="chip" onclick={() => detail.set(null)}>Back to Home</button>
            <span role="status">{failed ? 'Could not open this card. Return Home and try again.' : 'Opening…'}</span>
          </div>
        </div>
      {/if}
    {/if}
    <!-- The three lanes are in reading order. kitchen.css sets each place on the four columns. -->
    <div class="wide" inert={!!$detail || !ready}>
      {#each $slotOrder.slice(0, LEAD) as id, place (id)}
        <div class="place" data-place={place} data-fit={fitOf(place)}>
          <ModuleSlot slotId="home.{id}" label={labels.get(id) ?? id} {load} />
        </div>
      {/each}
    </div>
    <div class="lane keep" inert={!!$detail || !ready}>
      {#each EVERYDAY_LAYOUT.fixed as slot (slot.id)}
        <div class="place" data-place="fixed" data-keep={slot.id} data-fit={EVERYDAY_LAYOUT.keep.fit}>
          <ModuleSlot slotId="home.{slot.id}" label={slot.label} {load} />
        </div>
      {/each}
    </div>
    <div class="lane free" inert={!!$detail || !ready}>
      {#each $slotOrder.slice(LEAD) as id, index (id)}
        <div class="place" data-place={LEAD + index} data-fit={fitOf(LEAD + index)}>
          <ModuleSlot slotId="home.{id}" label={labels.get(id) ?? id} {load} />
        </div>
      {/each}
    </div>
  {/if}
</section>

<style>
  /* A lock or door never reads as current before Home itself has sent it again. Nothing moves. */
  :global {
    .place { transition: opacity var(--press); }
    .held .place:has([data-slot='home.locks'], [data-slot='home.garage']) { opacity: 0.5; }
    /* How long ago is true only of a reading from now. The words keep their room. */
    .held .beat > span { visibility: hidden; }
  }
</style>
