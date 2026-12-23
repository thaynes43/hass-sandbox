<script lang="ts">
  import type { PosterQueue } from '../core/movie-posters.ts'
  import { staleNotice } from '../core/status.ts'
  import { route, session, themeOpen } from '../shell/runtime.ts'

  // `keep` leaves the previous picture up until the next one is here.
  let { revision, album, art, yard, keep, queue }: { revision: string; album?: string; art?: boolean; yard?: boolean; keep?: boolean; queue?: PosterQueue } = $props()
  const live = session.state
  const active = $derived(yard ? $route.slug === 'front-yard' : $route.kind === 'home')
  const current = $derived(!$live.denied && !$live.stale && $live.available &&
    (!active || !staleNotice($live, yard ? 'rooms/front-yard' : 'home')))
  const canLoad = $derived(active && $live.phase === 'live' &&
    $live.viewId === (yard ? 'rooms/front-yard' : 'home') && $live.requestedViewId === $live.viewId)
  // A timer tick can replace a reading with an equivalent object. Only a
  // new revision should cancel the request.
  const source = $derived((yard ? './assets/yard/' : art ? './assets/art/' : './assets/frame/') + revision)
  let visible = $state.raw(!document.hidden)
  let url = $state.raw<string | null>(null)
  let owned = ''
  let shownSource = ''
  let previousAlbum: string | undefined
  let expiry: ReturnType<typeof setTimeout> | undefined
  function show(next: string | null) {
    clearTimeout(expiry)
    expiry = undefined
    if (owned) URL.revokeObjectURL(owned)
    owned = next ?? ''
    url = next
  }

  // Retain a frame during rotation only within its album. A late name for
  // the displayed revision needs no new request, even during a retry.
  $effect.pre(() => {
    if (album !== previousAlbum && owned && source !== shownSource) show(null)
    previousAlbum = album
  })

  $effect(() => {
    const change = () => { visible = !document.hidden }
    document.addEventListener('visibilitychange', change)
    return () => {
      document.removeEventListener('visibilitychange', change)
      show(null)
    }
  })

  // A revision is an opaque reference to the current frame. No file name,
  // upstream URL, photo library access or independent polling in the browser.
  $effect(() => {
    if (!visible || !current) return show(null)
    // A room covers Home, without starting or retrying hidden image work.
    // A decoded frame can remain behind it only while this connection is healthy.
    if (!canLoad) return
    if (owned && source === shownSource) return
    // An illustration belongs to one caption. Never show the previous
    // artwork under the next caption while its request is in flight.
    const path = source
    if (art || yard) {
      // Keep the current image across theme changes, but defer new work
      // until the picker uncovers the panel.
      if (owned && path === shownSource) return
      if (!keep) show(null)
      if ($themeOpen) return
    }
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
        const response = await fetch(path, {
          signal, mode: 'same-origin', redirect: 'error',
          cache: 'no-store', headers: { 'X-Panel-Frame': '1' },
        })
        if (response.status === 429 || response.status === 503) throw new Error()
        if (signal.aborted) return
        if (!response.ok || response.headers.get('content-type') !== 'image/jpeg') return show('')
        const image = await response.blob()
        if (signal.aborted) return
        show(image.size && image.size <= (yard ? 275_000 : art ? 48_000 : 24_000) ? URL.createObjectURL(image) : '')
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
    // A new revision cancels its predecessor's request, never the original
    // grace period for the last good image.
    if (owned) expiry ??= setTimeout(() => show(''), 18_000)
    start()
    return () => {
      clearTimeout(limit)
      clearTimeout(retry)
      controller.abort()
    }
  })
</script>

{#if url}
  <img class={yard ? 'yard-bg' : art ? 'art' : 'photo'} src={url} alt={art || yard ? '' : 'Current Immich selection'} decoding="async" onerror={() => show('')} />
{:else if !art && !yard}
  <span class="photo muted">{url === '' ? 'Photo unavailable' : ''}</span>
{/if}
