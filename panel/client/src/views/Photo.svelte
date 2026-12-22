<script lang="ts">
  import { staleNotice } from '../core/status.ts'
  import { route, session, themeOpen } from '../shell/runtime.ts'

  let { revision, album, art, yard }: { revision: string; album?: string; art?: boolean; yard?: boolean } = $props()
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
  let ratio = $state.raw(3 / 4)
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
      show(null)
      if ($themeOpen) return
    }
    const controller = new globalThis.AbortController()
    const signal = controller.signal
    let retry: ReturnType<typeof setTimeout> | undefined
    async function load() {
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
        retry = setTimeout(load, 6000)
        return
      }
      clearTimeout(limit)
    }
    // A new revision cancels its predecessor's request, never the original
    // grace period for the last good image.
    if (owned) expiry ??= setTimeout(() => show(''), 18_000)
    const limit = setTimeout(() => { controller.abort(); show('') }, 18_000)
    void load()
    return () => {
      clearTimeout(limit)
      clearTimeout(retry)
      controller.abort()
    }
  })
</script>

{#if art || yard}
  {#if url}
    <img class={yard ? 'yard-bg' : 'art'} src={url} alt="" decoding="async" onerror={() => show('')} />
  {/if}
{:else}
  <span class="photo-frame" style:--photo-ratio={ratio}>
    {#if url}
      <img class="photo" src={url} alt="Current Immich selection" decoding="async"
        onload={({ currentTarget }) => {
          if (currentTarget instanceof globalThis.HTMLImageElement) ratio = currentTarget.naturalWidth / currentTarget.naturalHeight
        }}
        onerror={() => show('')} />
    {:else}
      <span class="photo muted">{url === '' ? 'Photo unavailable' : ''}</span>
    {/if}
  </span>
{/if}
