<script lang="ts">
  import { hrefFor } from '../core/router.ts'
  import { showsReadings } from '../core/status.ts'
  import { ROOM_GROUPS, roomGlance } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { featureLoader } from '../shell/registry.ts'
  import { detail, route, session, theme, view } from '../shell/runtime.ts'
  import Photo from './Photo.svelte'
  import Detail from './Detail.svelte'
  import StatePane from './StatePane.svelte'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const load = featureLoader('room.group')
  const COLUMNS = 4
  const yard = $derived($route.slug === 'front-yard' && $view.entries.filter(e => e.yard))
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
  // Groups go to whichever column is shortest so far, so a long group does not leave the others empty.
  const columns = $derived.by(() => {
    const filled: { id: string; label: string }[][] = Array.from({ length: COLUMNS }, () => [])
    const heights = filled.map(() => 0)
    for (const [id, label] of ROOM_GROUPS) {
      const size = $view.byGroup[id]?.length ?? 0
      if (size === 0) continue
      const target = heights.indexOf(Math.min(...heights))
      filled[target].push({ id, label })
      heights[target] += size + 1
    }
    return filled
  })
  // What this room's own entries report, in a few words. It is empty when they report none of it.
  const glance = $derived(shown ? roomGlance($view.entries) : [])
  const named = $derived($view.entries.some(entry => entry.glanceOrder && entry.glanceLabel))
</script>

<section class="room" data-view={slotId} data-testid="panel-room" data-room={$route.slug} aria-label={$route.label}>
  {#if !shown}
    <StatePane label={$route.label} />
  {:else}
    {#if $detail}
      <Detail />
    {/if}
    <div class="line roomhead" inert={!!$detail}>
      {#if !$detail}
        <a class="chip" href={hrefFor('home')} data-testid="back"><Icon name="back" />Back to Home</a>
      {/if}
      <h1 class="grow ell">{$route.label}</h1>
      {#if !named && glance.length > 0}
        <span class="glance muted" data-testid="room-status">
          {#each glance as item, index (item.id)}{index > 0 ? ' · ' : ''}<span data-glance={item.id} data-tone={item.tone}>{item.text}</span>{/each}
        </span>
      {/if}
      <span class="muted" data-testid="room-count">
        {$view.entries.length === 1 ? '1 item' : `${$view.entries.length} items`}
      </span>
    </div>
    {#if named && glance.length > 0}
      <div class="glance room-facts muted" data-testid="room-status" role="list" aria-label="Room readings" inert={!!$detail}>
        {#each glance as item (item.id)}
          <span role="listitem" data-glance={item.id} data-tone={item.tone}>{item.text}</span>
        {/each}
      </div>
    {/if}
    <div class="bank-window" inert={!!$detail}>
      {#if yard && yard.length}
        <div class="yard">
          <Photo yard revision={($theme.mode === 'auto' ? night : $theme.mode === 'dark') ? 'dusk' : 'day'} />
          {#each yard as entry (entry.key)}
            <button
              type="button"
              data-yard={entry.yard}
              data-state={entry.state === 'on' || entry.state === 'off' ? entry.state : 'unknown'}
              aria-label={entry.label + ', ' + (entry.state || 'unavailable')}
              onclick={() => detail.set({ title: entry.label, key: entry.key })}
            ></button>
          {/each}
        </div>
      {/if}
      <div class="banks" data-testid="room-scroll">
        {#each columns as column, index (index)}
          <div class="stack">
            {#each column as group (group.id)}
              <ModuleSlot slotId="room.{group.id}" label={group.label} {load} />
            {/each}
          </div>
        {/each}
        {#if $view.entries.length === 0}
          <p class="card muted empty">Nothing is reported for this room.</p>
        {/if}
      </div>
    </div>
  {/if}
</section>
