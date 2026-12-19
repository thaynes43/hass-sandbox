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
    const path = './assets/frame/' + revision
    let retry: ReturnType<typeof setTimeout> | undefined
    async function load() {
      try {
        const response = await fetch(path, {
          signal, mode: 'same-origin', redirect: 'error',
          cache: 'no-store', headers: { 'X-Panel-Frame': '1' },
        })
        if (response.status === 429 || response.status === 503) throw new Error()
        if (!response.ok || response.headers.get('content-type') !== 'image/jpeg') return
        const image = await response.blob()
        if (!signal.aborted && image.size && image.size <= 24_000) {
          owned = URL.createObjectURL(image)
          url = owned
        }
      } catch {
        // One retry for a transient fault, after the gateway's failure cache.
        if (!signal.aborted && !retry) retry = setTimeout(load, 6000)
      }
    }
    void load()
    return () => {
      clearTimeout(retry)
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
