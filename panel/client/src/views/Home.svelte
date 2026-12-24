<script lang="ts">
  import { tick, untrack } from 'svelte'
  import { EVERYDAY_LAYOUT, LABELS, leadingPlaces } from '../core/layout.ts'
  import { showsReadings } from '../core/status.ts'
  import Lost from '../shell/Lost.svelte'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { featureLoader } from '../shell/registry.ts'
  import { arrange, detail, homeHeld, homeView as view, route, session, slotOrder } from '../shell/runtime.ts'
  import StatePane from './StatePane.svelte'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const load = featureLoader('home.group')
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
  /** Its file did not come. Otherwise another session replaced the one tapped. */
  let lost = $state(false)
  let attempt = $state(0)
  const close = () => detail.set(null)
  // Under a sheet, and until Home has answered after a room, its cards take nothing. As a listener, because the
  // attribute `inert` makes the browser style every element of Home again, which a wall display feels at each tap.
  function shut(event: globalThis.Event): void {
    if (ready && !$detail || !(event.target as globalThis.Element).closest('.place')) return
    event.stopPropagation()
  }
  /** A lock or door never reads as current before Home itself has sent it again. */
  const held = (id: string) => $homeHeld && (id === 'locks' || id === 'garage')
  $effect.pre(() => {
    if (!opening) return
    void attempt
    const opener = document.activeElement as globalThis.HTMLElement
    const epoch = untrack(() => $live.epoch)
    let active = true
    const lose = () => { if (active) { failed = true; lost = true } }
    const late = setTimeout(lose, 10_000)
    void import('./Detail.svelte').then(module => {
      if (!active) return
      clearTimeout(late)
      // Never open controls for a session that replaced the one tapped.
      if (epoch !== $live.epoch) failed = true
      else Detail = module.default
    }, lose)
    return () => {
      active = false
      clearTimeout(late)
      Detail = undefined
      failed = false
      lost = false
      void tick().then(() => {
        if (opener?.isConnected && !opener.closest('[inert]')) opener.focus({ preventScroll: true })
      })
    }
  })
</script>

<section
  class="home"
  class:arranging={$arrange.on}
  aria-busy={!ready}
  onclickcapture={shut}
  onpointerdowncapture={shut}
  ontouchstartcapture={shut}
  oninputcapture={shut}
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
      {:else if failed}
        <Lost label={$detail?.title ?? ''} {lost} retry={() => { attempt += 1 }} to="Home" back={close} />
      {:else}
        <div class="detail wait">
          <div class="line">
            <button type="button" class="chip" onclick={close}>Back to Home</button>
            <span role="status">Opening…</span>
          </div>
        </div>
      {/if}
    {/if}
    <!-- The three lanes are in reading order. kitchen.css sets each place on the four columns. -->
    <div class="wide">
      {#each $slotOrder.slice(0, LEAD) as id, place (id)}
        <div class="place" class:held={held(id)} data-place={place} data-fit={fitOf(place)}>
          <ModuleSlot slotId="home.{id}" label={LABELS.get(id) ?? id} {load} />
        </div>
      {/each}
    </div>
    <div class="lane keep">
      {#each EVERYDAY_LAYOUT.fixed as slot (slot.id)}
        <div class="place" class:held={held(slot.id)} data-place="fixed" data-keep={slot.id} data-fit={EVERYDAY_LAYOUT.keep.fit}>
          <ModuleSlot slotId="home.{slot.id}" label={slot.label} {load} />
        </div>
      {/each}
    </div>
    <div class="lane free">
      {#each $slotOrder.slice(LEAD) as id, index (id)}
        <div class="place" class:held={held(id)} data-place={LEAD + index} data-fit={fitOf(LEAD + index)}>
          <ModuleSlot slotId="home.{id}" label={LABELS.get(id) ?? id} {load} />
        </div>
      {/each}
    </div>
  {/if}
</section>

<style>
  /* Nothing moves. The mark is on the one place: on Home itself it would cost the style of every card. */
  .place { transition: opacity var(--press); }
  .held { opacity: 0.5; }
</style>
