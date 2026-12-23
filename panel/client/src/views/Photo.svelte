<script lang="ts">
  import { pictures, posters } from '../core/posters.ts'
  import { staleNotice } from '../core/status.ts'
  import { foreground, route, session, themeOpen } from '../shell/runtime.ts'

  // An illustration, from the pictures this display holds, or the yard background, which is let go
  // with its room. `keep` leaves the previous picture up until the next one is here. Without it,
  // the previous artwork never shows under the next caption.
  let { revision, yard, keep }: { revision: string; yard?: boolean; keep?: boolean } = $props()
  // svelte-ignore state_referenced_locally
  const store = yard ? pictures(275_000, './assets/yard/', 0, true) : posters
  const { held } = store
  const live = session.state
  const active = $derived(yard ? $route.slug === 'front-yard' : $route.kind === 'home')
  const current = $derived(!$live.denied && !$live.stale && $live.available &&
    (!active || !staleNotice($live, yard ? 'rooms/front-yard' : 'home')))
  const canLoad = $derived(active && $live.phase === 'live' &&
    $live.viewId === (yard ? 'rooms/front-yard' : 'home') && $live.requestedViewId === $live.viewId)

  let shown = ''
  const url = $derived.by(() => {
    shown = (current ? $held.get(revision)?.src ?? (keep && shown) : '') || ''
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
  <img class={yard ? 'yard-bg' : 'art'} src={url} alt="" decoding="sync" />
{/if}
