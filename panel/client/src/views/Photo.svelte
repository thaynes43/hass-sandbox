<script lang="ts">
  import { untrack } from 'svelte'
  import { pictures, posters } from '../core/posters.ts'
  import { staleNotice } from '../core/status.ts'
  import { foreground, route, session, themeOpen } from '../shell/runtime.ts'

  // An illustration (`art`) or the yard background, by its opaque revision. The photo frame has
  // its own carousel. `keep` leaves the previous picture up until the next one is here. Without
  // it an illustration belongs to one caption, and is never shown under the next.
  let { revision, yard, keep }: { revision: string; art?: boolean; yard?: boolean; keep?: boolean } = $props()
  const live = session.state
  // The yard's names are not revisions, so what is fetched for one visit does not outlive it.
  const { held, want, clear } = untrack(() => yard ? pictures(275_000, './assets/yard/', 1) : posters)
  const place = $derived(yard ? 'rooms/front-yard' : 'home')
  const active = $derived(yard ? $route.slug === 'front-yard' : $route.kind === 'home')
  const current = $derived(!$live.denied && !$live.stale && $live.available && (!active || !staleNotice($live, place)))
  let last = ''
  const url = $derived(last = current ? $held.get(revision)?.src ?? (keep ? last : '') : '')

  const me = {}
  $effect(() => {
    if ($live.denied) {
      want(me, [])
      clear()
    } else if (active && $foreground && !$themeOpen && $live.phase === 'live' && $live.viewId === place && $live.requestedViewId === place) {
      // A room or the picker over Home starts nothing, and takes nothing away.
      want(me, [revision])
    }
  })
  $effect(() => () => {
    want(me, [])
    if (yard) clear()
  })
</script>

{#if url}
  <img class={yard ? 'yard-bg' : 'art'} src={url} alt="" decoding="sync" />
{/if}
