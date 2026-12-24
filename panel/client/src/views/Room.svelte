<script lang="ts">
  import { onMount } from 'svelte'
  import { sheet } from './sheet.ts'
  import { showsReadings } from '../core/status.ts'
  import { roomGlance } from '../core/room-glance.ts'
  import { attributeRows } from '../core/attribute-rows.ts'
  import type { Entry } from '../core/view-model.ts'
  import { loadRoomPreference, roomSections, resetRoomPreference, saveRoomPreference,
    type RoomPreference, type RoomSection } from '../core/room-order.ts'
  import { fitRoom, type Bank } from '../core/room-plan.ts'
  import { roomFacts, roomLayout, shadePresets } from '../core/room-sections.ts'
  import { tall } from '../core/device-keys.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, now, route, session, theme, view, editingRoom, storage, DISPLAY_ID, noteFault, goHome } from '../shell/runtime.ts'
  import '../styles/room.css'
  import '../styles/yard.css'
  import RoomBank from './RoomBank.svelte'
  import RoomEdit from './RoomEdit.svelte'
  import YardMap from './YardMap.svelte'
  import DeviceDetail from './DeviceDetail.svelte'
  import Facts from './Facts.svelte'
  import History from './History.svelte'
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
    behavior = sheet(sheetNode, { close: goHome, enabled: !$detail })
    entering = sheetNode.classList.contains('sheet-enter')
    if (!document.querySelector('main.theming')) sheetNode.querySelector<globalThis.HTMLElement>('[data-sheet-handle]')?.focus({ preventScroll: true })
    return () => behavior?.destroy()
  })
  $effect(() => {
    const enabled = !$detail
    behavior?.update({ close: goHome, enabled })
  })

  const retryOf = (_error: unknown, reset: () => void) => reset
  const live: Readable<ReadOnlySessionState & Pick<SessionState, 'grants'>> = session.state
  // Arrange suspends gestures, but should show the same default layout.
  const grants = $derived($live.grants)
  const presets = $derived(shadePresets($view))
  const sections = $derived(roomLayout($view, grants, presets))
  const curated = $derived($view.entries.some(e => e.roomOrder))
  let changed = $state.raw<RoomPreference | null>(null)
  let kept = $state.raw(true)
  let arrangeButton = $state.raw<globalThis.HTMLButtonElement>()
  const preference = $derived(changed ?? loadRoomPreference(storage(), DISPLAY_ID, slotId, sections))
  const visible = $derived(roomSections(sections, preference))
  const rows = $derived(visible.flatMap(section => section.entries))
  let windowHeight = $state.raw(0)
  // A graph needs a second row, and so does a device with presets or a row of keys that this display may press.
  // A speaker gives its row up before the room has to scroll: play and volume stay on it, the rest is in the sheet.
  const plan = $derived(fitRoom($route.slug ?? '', visible, windowHeight,
    entry => entry.power || !!presets.get(entry.key)?.some(p => grants?.includes(p.entry.key + '.activate')) ||
      (tall(entry) && !!grants?.some(id => id.startsWith(entry.key + '.key_'))),
    entry => entry.kind === 'media_player'))
  let more = $state.raw(false)
  let list = $state.raw<globalThis.HTMLElement>()
  const mark = () => { more = !!list && list.scrollHeight - list.scrollTop - list.clientHeight > 4 }
  $effect(() => { if (plan) mark() })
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

  // The frame with the room's name comes first, and the devices once it moves. On a wall display they take most of
  // a second, and until then nothing would show that the tap was felt. Without motion, or a browser, nothing waits.
  let entering = $state.raw(false)
  // Only this room's model is shown. Until its snapshot lands the room says it is loading.
  const shown = $derived(!entering && $view.viewId === $route.viewId && showsReadings($live, $route.viewId))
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
  const named = $derived($view.entries.some(entry => entry.glanceOrder && entry.glanceLabel))
  const facts = $derived(curated && named ? roomFacts($view.entries, preference.muted) : rows)
  const glance = $derived(shown ? roomGlance(facts) : [])
  // "Vacant" means nothing without its place, so the readings of one place stay together.
  const places = $derived(glance.reduce<(typeof glance)[]>((all, item) => {
    if (item.group && item.group === all.at(-1)?.[0].group) all.at(-1)?.push(item)
    else all.push([item])
    return all
  }, []))
</script>

{#snippet bank(section: RoomSection<Entry>, plan?: Bank<RoomSection<Entry>>)}
  <svelte:boundary onerror={noteFault}>
    <RoomBank {section} {plan} {presets} {controls} />
    {#snippet failed(error, reset)}
      <button type="button" class="chip" onclick={retryOf(error, reset)}>Retry {section.label}</button>
    {/snippet}
  </svelte:boundary>
{/snippet}

<div class="room" class:sheet-covered={!!$detail} bind:this={sheetNode} data-view={slotId} data-testid="panel-room" data-room={$route.slug} role="dialog" aria-label={$route.label}
  onanimationstart={() => { entering = false }}>
  <button type="button" class="sheet-handle" data-sheet-handle data-sheet-close aria-label="Dismiss room" inert={!!$detail}><span></span></button>
  {#if shown && $editingRoom}
    <RoomEdit room={slotId} label={$route.label} {sections} {preference} onsave={save} oncancel={() => editingRoom.set(false)} />
  {:else}
    {#if $detail}
      <button type="button" class="scrim room-scrim" tabindex="-1" aria-label="Dismiss details" onclick={closeDetail}></button>
      <Detail {controls}>
        {#snippet device(entry: Entry)}
          {@const rows = attributeRows(entry, $now)}
          <DeviceDetail {entry} {controls} />
          {#if entry.past}<History {entry} few />{/if}
          {#if rows.length}<section class="card stack" data-testid="facts-{entry.key}"><p>Details</p><Facts {rows} /></section>{/if}
        {/snippet}
      </Detail>
    {/if}
    <div class="line roomhead" inert={!!$detail}>
      <button type="button" class="chip close" aria-label="Close room" data-testid={$detail || !shown ? undefined : 'back'} data-sheet-close><Icon name="close" />Close</button>
      <h1 class="ell">{$route.label}</h1>
      {#if shown}
      <!-- The readings share the title's line, so the devices get the height. -->
      <div class="glance room-facts grow muted" data-testid="room-status" role="list" aria-label="Room readings">
        {#each places as place (place[0].id)}
          <div role="presentation">
            {#each place as item (item.id)}
              <span role="listitem" data-glance={item.id} data-tone={item.tone}>{#if item.head}<b>{item.head}</b>{/if}{item.text.slice(item.head?.length)}</span>
            {/each}
          </div>
        {/each}
      </div>
      <span class="count" data-testid="room-count">
        {rows.length === 1 ? '1 item' : `${rows.length} items`}
      </span>
      <button type="button" class="chip" bind:this={arrangeButton} data-testid="room-arrange"
        onclick={() => editingRoom.set(true)}><Icon name="swap" />Arrange</button>
      {/if}
    </div>
    {#if !kept}<div role="status">Changes last until you leave this room.</div>{/if}
    <div class="bank-window" bind:clientHeight={windowHeight} inert={!!$detail}>
      {#if !shown}
        <StatePane label={$route.label} />
      {:else}
      {#if yard && yard.length}
        <YardMap entries={yard} {controls} revision={($theme.mode === 'auto' ? night : $theme.mode === 'dark') ? 'dusk' : 'day'} />
      {/if}
      <div class="banks" class:curated bind:this={list} onscroll={mark} data-testid="room-scroll"
        style:--snap-step={curated ? `${plan.step}px` : undefined} style:--head={curated ? `${plan.head}px` : undefined}
        style:--room={curated ? `${plan.height}px` : undefined}>
        {#if !rows.length}
          <p class="card muted empty">{sections.length ? 'All items hidden. Open Arrange to show them.' : 'Nothing is reported for this room.'}</p>
        {:else if curated}
          {#each plan.bands as band, i (i)}
            <div class="band" class:pair={band.length > 1}>
              {#each band as side, j (j)}
                <div>{#each side as item (item.section.id)}{@render bank(item.section, item)}{/each}</div>
              {/each}
            </div>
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
      {#if curated && more}<div class="more" aria-hidden="true">More<Icon name="next" /></div>{/if}
      {/if}
    </div>
  {/if}
</div>

<style>
  /* The house usually answers before anyone could read this. It is said only when somebody really waits. */
  .bank-window > :global(.pane) { margin: auto; }
  .bank-window > :global([aria-busy='true']) { transition: opacity 0s 3s; }
  @starting-style { .bank-window > :global([aria-busy='true']) { opacity: 0; } }
  .room .banks.curated { display: block; }
  .pair { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: clamp(18px, 1.5vw, 32px); }
  /* The Kitchen's four top columns continue through the two pairs below. */
  .room[data-room='kitchen-dining'] .pair { column-gap: 10px; }
  .roomhead > .chip, h1 { flex: none; }
  .roomhead > .chip { font: inherit; }
  .count { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
  /* A room taller than its sheet says so. The list itself stops between rows. */
  .bank-window { position: relative; }
  .more { position: absolute; bottom: 0; left: 50%; display: flex; align-items: center; gap: 6px; padding: 5px 14px 5px 18px; border-radius: 20px;
    transform: translateX(-50%); background: var(--high); color: var(--ink); font: 500 15px/1.2 var(--font); box-shadow: 0 2px 14px var(--scrim); pointer-events: none; }
  .more :global(svg) { width: 18px; height: 18px; transform: rotate(90deg); }
</style>
