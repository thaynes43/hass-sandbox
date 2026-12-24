<script lang="ts">
  import { pictures, posters } from '../core/posters.ts'
  import { staleNotice } from '../core/status.ts'
  import { foreground, route, session, themeOpen } from '../shell/runtime.ts'

  // An illustration, from the pictures this display holds, or the yard background, which is let go
  // with its room. `of` is the item of a room whose picture it is. `keep` leaves the previous picture up until the next one is here. Without it,
  // the previous artwork never shows under the next caption.
  let { revision, yard, keep, of }: { revision: string; yard?: boolean; keep?: boolean; of?: string } = $props()
  // svelte-ignore state_referenced_locally
  const store = yard ? pictures(275_000, './assets/yard/', 0, true) : posters
  const { held } = store
  const live = session.state
  // The gateway has the picture only while its view is open: a room beside this one waits.
  const view = $derived(yard ? 'rooms/front-yard' : of ? $route.viewId : 'home')
  const active = $derived($route.viewId === view && (!of || of in ($live.model ?? {})))
  const current = $derived(!$live.denied && !$live.stale && $live.available &&
    (!active || !staleNotice($live, view)))
  const canLoad = $derived(active && $live.phase === 'live' &&
    $live.viewId === view && $live.requestedViewId === $live.viewId)

  let shown = ''
  const url = $derived.by(() => {
    shown = (current && ($held.get(revision)?.src ?? (keep && shown))) || ''
    return shown
  })

  // A room or the theme picker covers Home without starting hidden work. What is here stays.
  const me = {}
  $effect(() => store.want(me, $foreground && current && canLoad && !$themeOpen ? [revision] : []))
  $effect(() => { if ($live.denied) store.clear() })
  $effect(() => () => {
    store.want(me, [])
    if (yard) store.clear()
  })
</script>

{#if url}
  <img class="{yard ? 'yard-bg' : 'art'}" src={url} alt="" decoding="sync" />
{/if}
