<script lang="ts">
  import { staleNotice } from '../core/status.ts'
  import { session } from '../shell/runtime.ts'

  let { revision }: { revision: string } = $props()
  const live = session.state
  const current = $derived(!staleNotice($live, 'home'))
  let visible = $state(!document.hidden)
  let url = $state('')

  $effect(() => {
    const change = () => { visible = !document.hidden }
    document.addEventListener('visibilitychange', change)
    return () => document.removeEventListener('visibilitychange', change)
  })

  // A revision is an opaque reference to the current frame. No file name,
  // upstream URL, photo library access or independent polling in the browser.
  $effect(() => {
    if (!visible || !current) return
    const controller = new globalThis.AbortController()
    const signal = controller.signal
    let owned = ''
    fetch('./assets/frame/' + revision, {
      signal, mode: 'same-origin', redirect: 'error',
      cache: 'no-store', headers: { 'X-Panel-Frame': '1' },
    }).then(async (response) => {
      if (!response.ok || response.headers.get('content-type') !== 'image/jpeg') return
      const image = await response.blob()
      if (!signal.aborted && image.size && image.size <= 100000) {
        owned = URL.createObjectURL(image)
        url = owned
      }
    }).catch(() => { /* Keep the published playback state and filter visible. */ })
    return () => {
      controller.abort()
      if (owned) URL.revokeObjectURL(owned)
      url = ''
    }
  })
</script>

{#if url}
  <img class="photo" src={url} alt="Current Immich selection" decoding="async" onerror={() => url = ''} />
{:else}
  <span class="muted">Photo unavailable</span>
{/if}
