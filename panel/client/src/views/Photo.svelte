<script lang="ts">
  import { fetchPicture } from '../core/carousel.ts'
  import type { PosterQueue } from '../core/movie-posters.ts'
  import { staleNotice } from '../core/status.ts'
  import { route, session, themeOpen } from '../shell/runtime.ts'

  // An illustration (`art`) or the yard background. The photo frame has its own carousel.
  // `keep` leaves the previous picture up until the next one is here.
  let { revision, art, yard, keep, queue }: { revision: string; art?: boolean; yard?: boolean; keep?: boolean; queue?: PosterQueue } = $props()
  const live = session.state
  const active = $derived(yard ? $route.slug === 'front-yard' : $route.kind === 'home')
  const current = $derived(!$live.denied && !$live.stale && $live.available &&
    (!active || !staleNotice($live, yard ? 'rooms/front-yard' : 'home')))
  const canLoad = $derived(active && $live.phase === 'live' &&
    $live.viewId === (yard ? 'rooms/front-yard' : 'home') && $live.requestedViewId === $live.viewId)
  // A timer tick can replace a reading with an equivalent object. Only a
  // new revision should cancel the request.
  const source = $derived((yard ? './assets/yard/' : './assets/art/') + revision)
  let visible = $state.raw(!document.hidden)
  let url = $state.raw<string | null>(null)
  let owned = ''
  let shownSource = ''
  function show(next: string | null) {
    if (owned) URL.revokeObjectURL(owned)
    owned = next ?? ''
    url = next
  }

  $effect(() => {
    const change = () => { visible = !document.hidden }
    document.addEventListener('visibilitychange', change)
    return () => {
      document.removeEventListener('visibilitychange', change)
      show(null)
    }
  })

  // A revision is an opaque reference. No file name, upstream URL, photo
  // library access or independent polling in the browser.
  $effect(() => {
    if (!visible || !current) return show(null)
    // A room covers Home, without starting or retrying hidden image work.
    // A decoded frame can remain behind it only while this connection is healthy.
    if (!canLoad) return
    // Keep the current image across theme changes, but defer new work
    // until the picker uncovers the panel.
    const path = source
    if (owned && path === shownSource) return
    // An illustration belongs to one caption. Never show the previous
    // artwork under the next caption while its request is in flight.
    if (!keep) show(null)
    if ($themeOpen) return
    const controller = new globalThis.AbortController()
    const signal = controller.signal
    let retry: ReturnType<typeof setTimeout> | undefined
    let limit: ReturnType<typeof setTimeout> | undefined
    function start() {
      if (queue) queue(path, signal, load)
      else void load()
    }
    async function load() {
      // Only time work after the sheet admits it, including a transient retry.
      limit ??= setTimeout(() => { controller.abort(); show('') }, 18_000)
      try {
        const image = await fetchPicture(path, yard ? 275_000 : art ? 64_000 : 48_000, signal)
        if (signal.aborted) return URL.revokeObjectURL(image)
        show(image)
        shownSource = path
      } catch {
        if (signal.aborted) return
        if (retry) return show('')
        // One retry for a transient fault, after the gateway's failure cache.
        retry = setTimeout(start, 6000)
        return
      }
      clearTimeout(limit)
      return !!owned
    }
    start()
    return () => {
      clearTimeout(limit)
      clearTimeout(retry)
      controller.abort()
    }
  })
</script>

{#if url}
  <img class={yard ? 'yard-bg' : 'art'} src={url} alt="" decoding="async" onerror={() => show('')} />
{/if}
