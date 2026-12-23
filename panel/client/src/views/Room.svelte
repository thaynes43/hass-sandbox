<script lang="ts">
  import { onMount } from 'svelte'
  import { sheet } from './sheet.ts'
  import { showsReadings } from '../core/status.ts'
  import { roomGlance } from '../core/room-glance.ts'
  import type { Entry } from '../core/view-model.ts'
  import { loadRoomPreference, roomSections, resetRoomPreference, saveRoomPreference,
    type RoomPreference, type RoomSection } from '../core/room-order.ts'
  import { roomLayout } from '../core/room-sections.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, route, session, theme, view, editingRoom, storage, DISPLAY_ID, noteFault, goHome } from '../shell/runtime.ts'
  import '../styles/room.css'
  import '../styles/yard.css'
  import RoomBank from './RoomBank.svelte'
  import RoomEdit from './RoomEdit.svelte'
  import YardMap from './YardMap.svelte'
  import DeviceDetail from './DeviceDetail.svelte'
  import Detail from './Detail.svelte'
  import StatePane from './StatePane.svelte'

  import type { DeviceControls } from '../core/device-controls.ts'
  import type { ReadOnlySessionState, SessionState } from '../core/session.ts'
  import type { Readable } from '../core/store.ts'

  let { slotId, controls }: { slotId: string; controls?: DeviceControls } = $props()

  let sheetNode = $state.raw<globalThis.HTMLElement>()
  let behavior: ReturnType<typeof sheet> | undefined
  onMount(() => {
    if (!sheetNode) return
    behavior = sheet(sheetNode, { close: goHome, enabled: !$detail, state: session.state })
    if (!document.querySelector('main.theming')) sheetNode.querySelector<globalThis.HTMLElement>('[data-sheet-handle]')?.focus({ preventScroll: true })
    return () => behavior?.destroy()
  })
  $effect(() => {
    const enabled = !$detail
    behavior?.update({ close: goHome, enabled, state: session.state })
  })

  const retryOf = (_error: unknown, reset: () => void) => reset
  const live: Readable<ReadOnlySessionState & Pick<SessionState, 'grants'>> = session.state
  // Arrange suspends gestures, but should show the same default layout.
  const grants = $derived($live.grants)
  const sections = $derived(roomLayout($view, grants))
  const curated = $derived($view.entries.some(e => e.roomOrder))
  let changed = $state.raw<RoomPreference | null>(null)
  let kept = $state.raw(true)
  let arrangeButton = $state.raw<globalThis.HTMLButtonElement>()
  const preference = $derived(changed ?? loadRoomPreference(storage(), DISPLAY_ID, slotId, sections))
  const visible = $derived(roomSections(sections, preference))
  const rows = $derived(visible.flatMap(section => section.entries))
  const yard = $derived($route.slug === 'front-yard' && rows.filter(e => e.yard))

  function closeDetail() {
    const popup = sheetNode?.querySelector('[data-sheet]')
    if (!popup || popup.dispatchEvent(new globalThis.Event('sheet-dismiss', { cancelable: true }))) detail.set(null)
  }

  function save(next: RoomPreference, reset: boolean) {
    kept = reset
      ? resetRoomPreference(storage(), DISPLAY_ID, slotId, sections).saved
      : saveRoomPreference(storage(), DISPLAY_ID, slotId, sections, next)
    changed = next
    editingRoom.set(false)
  }

  let returning = false
  $effect(() => {
    if ($editingRoom) returning = true
    else if (returning) {
      returning = false
      arrangeButton?.focus({ preventScroll: true })
    }
  })
  let night = $state.raw(false)
  $effect.pre(() => {
    if ($route.slug !== 'front-yard' || $theme.mode !== 'auto') return
    const query = window.matchMedia('(prefers-color-scheme: dark)')
    const sync = () => { night = query.matches }
    sync()
    query.addEventListener('change', sync)
    return () => query.removeEventListener('change', sync)
  })

  // Only this room's model is shown. Until its snapshot lands the room says it is loading.
  const shown = $derived($view.viewId === $route.viewId && showsReadings($live, $route.viewId))
  // Older snapshots still use the original device groups.
  const columns = $derived.by(() => {
    const filled: RoomSection<Entry>[][] = [[], [], [], []]
    const heights = filled.map(() => 0)
    for (const section of visible) {
      const target = heights.indexOf(Math.min(...heights))
      filled[target].push(section)
      heights[target] += section.entries.length + 1
    }
    return filled
  })
  // A summary-only reading can appear above the cards without a duplicate tile.
  const named = $derived($view.entries.some(entry => entry.glanceOrder && entry.glanceLabel))
  const facts = $derived(curated && named ? $view.entries.filter(e =>
    e.glanceOrder && e.glanceLabel && (e.roomOrder ? rows.includes(e) : !preference.muted?.includes(e.key))) : rows)
  const glance = $derived(shown ? roomGlance(facts) : [])
</script>

{#snippet bank(section: RoomSection<Entry>)}
  <svelte:boundary onerror={noteFault}>
    <RoomBank {section} {curated} {controls} model={$live.model} />
    {#snippet failed(error, reset)}
      <button type="button" class="chip" onclick={retryOf(error, reset)}>Retry {section.label}</button>
    {/snippet}
  </svelte:boundary>
{/snippet}

<div class="room" class:sheet-covered={!!$detail} bind:this={sheetNode} data-view={slotId} data-testid="panel-room" data-room={$route.slug} role="dialog" aria-label={$route.label}>
  <button type="button" class="sheet-handle" data-sheet-handle data-sheet-close aria-label="Dismiss room" inert={!!$detail}><span></span></button>
  {#if !shown}
    <button type="button" class="chip close" aria-label="Close room" data-sheet-close><Icon name="close" />Close</button>
    <StatePane label={$route.label} />
  {:else if $editingRoom}
    <RoomEdit room={slotId} label={$route.label} {sections} {preference} onsave={save} oncancel={() => editingRoom.set(false)} />
  {:else}
    {#if $detail}
      <button type="button" class="scrim room-scrim" tabindex="-1" aria-label="Dismiss details" onclick={closeDetail}></button>
      <Detail {controls}>
        {#snippet device(entry: Entry)}<DeviceDetail {entry} {controls} />{/snippet}
      </Detail>
    {/if}
    <div class="line roomhead" inert={!!$detail}>
      <button type="button" class="chip close" aria-label="Close room" data-testid={$detail ? undefined : 'back'} data-sheet-close><Icon name="close" />Close</button>
      <h1 class="grow ell">{$route.label}</h1>
      {#if !named && glance.length > 0}
        <span class="glance muted" data-testid="room-status">
          {#each glance as item, index (item.id)}{index > 0 ? ' · ' : ''}<span data-glance={item.id} data-tone={item.tone}>{item.text}</span>{/each}
        </span>
      {/if}
      <span class="muted" data-testid="room-count">
        {rows.length === 1 ? '1 item' : `${rows.length} items`}
      </span>
      <button type="button" class="chip" bind:this={arrangeButton} data-testid="room-arrange"
        onclick={() => editingRoom.set(true)}><Icon name="swap" />Arrange</button>
    </div>
    {#if !kept}<div role="status">Changes last until you leave this room.</div>{/if}
    {#if named && glance.length > 0}
      <div class="glance room-facts muted" data-testid="room-status" role="list" aria-label="Room readings" inert={!!$detail}>
        {#each glance as item (item.id)}
          <span role="listitem" data-glance={item.id} data-tone={item.tone}>{item.text}</span>
        {/each}
      </div>
    {/if}
    <div class="bank-window" inert={!!$detail}>
      {#if yard && yard.length}
        <YardMap entries={yard} {controls} revision={($theme.mode === 'auto' ? night : $theme.mode === 'dark') ? 'dusk' : 'day'} />
      {/if}
      <div class="banks" class:curated class:three={curated && $route.slug === 'entrance' && visible.length === 3} data-testid="room-scroll">
        {#if !rows.length}
          <p class="card muted empty">{sections.length ? 'All items hidden. Open Arrange to show them.' : 'Nothing is reported for this room.'}</p>
        {:else if curated}
          {#each visible as section (section.id)}
            {@render bank(section)}
          {/each}
        {:else}
          {#each columns as column, index (index)}
            <div class="stack">
              {#each column as section (section.id)}
                {@render bank(section)}
              {/each}
            </div>
          {/each}
        {/if}
      </div>
    </div>
  {/if}
</div>

<style>
  .room .banks.curated {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    column-gap: clamp(18px, 1.5vw, 32px);
    row-gap: 0;
    /* A stop must land between rows, including where a heading crosses the edge. */
    --snap-step: 62px;
    --room-line: 22px;
    --tile-pad: 5px;
  }
  @media (max-height: 820px) {
    .room .banks.curated {
      --snap-step: 56px;
      --room-line: 20px;
      --tile-pad: 4px;
    }
  }
  /* Continue the four Overview columns through the two pairs below. */
  .room[data-room='kitchen-dining'] .banks.curated { column-gap: 10px; }
  /* The Kitchen has seven rows including its headings. Keep a literal px
     value so scrollend can read the same step even on older WebViews. */
  @container (min-height: 504px) {
    .room[data-room='kitchen-dining'] .banks.curated { --snap-step: 72px; }
  }
  @container (min-height: 588px) {
    .room[data-room='kitchen-dining'] .banks.curated { --snap-step: 84px; }
  }
  @container (min-height: 658px) {
    .room[data-room='kitchen-dining'] .banks.curated { --snap-step: 94px; }
  }
  /* Three short areas read down the sheet in their saved order. Give each
     its own column so the final devices stay above the fold on Connect. */
  @media (min-width: 1150px) {
    .room .banks.curated.three {
      grid-template-columns: repeat(3, minmax(0, 1fr));
    }
  }
  @container (min-height: 432px) {
    .room .banks.curated.three { --snap-step: 72px; }
  }
  @container (min-height: 528px) {
    .room .banks.curated.three { --snap-step: 88px; }
  }
  .room .roomhead { font: 450 clamp(15px, 1vw, 18px)/1.25 var(--font); }
  .roomhead > .chip { flex: none; font: inherit; }
  .room .room-facts {
    gap: 6px 10px;
    font-size: clamp(14px, .92vw, 17px);
  }
  .room .room-facts > span {
    border: none;
    padding: 5px 10px;
    border-radius: 10px;
    background: color-mix(in srgb, var(--muted) 7%, transparent);
  }
</style>
