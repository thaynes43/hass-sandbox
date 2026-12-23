<script lang="ts">
  import { onMount } from 'svelte'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { countdownChannel, type Settings } from '../core/countdown-editor.ts'
  import { session } from '../shell/runtime.ts'

  let { available, managing = $bindable(false) }: { available: boolean; managing: boolean } = $props()
  // Capture once, before either the read or the optional editor import.
  const epoch = cardEpoch()
  const live = session.state
  let mounted = false
  const active = $derived(available && epoch !== undefined && $live.epoch === epoch &&
    $live.phase === 'live' && $live.available && !$live.stale && cardEpoch() === epoch)
  const channel = countdownChannel(epoch, () => mounted && active ? cardEpoch() : undefined, cardRequest)
  let allowed = $state(false)
  let opening = $state(false)
  let initial = $state.raw<Settings>()
  let CountdownEditor = $state.raw<typeof import('./CountdownEditor.svelte').default>()

  onMount(() => {
    mounted = true
    // No editor affordance on viewers, or when the display's read fails.
    if (active) void channel.read().then(() => allowed = true, () => {})
    return () => { mounted = false }
  })

  $effect(() => {
    if (!active) managing = false
  })

  async function open() {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !active || !allowed || opening) return
    opening = true
    try {
      CountdownEditor = (await import('./CountdownEditor.svelte')).default
      initial = await channel.read()
      managing = true
    } catch {
      allowed = false
    } finally {
      opening = false
    }
  }
</script>

{#if active && allowed}
  {#if managing && CountdownEditor && initial}
    <CountdownEditor {initial} {channel} close={() => { managing = false; initial = undefined }} />
  {:else}
    <button type="button" class="chip manage" data-testid="countdown-manage" disabled={opening} onclick={open}>
      {opening ? 'Opening…' : 'Manage countdowns'}
    </button>
  {/if}
{/if}

<style>
  .manage { flex: none; align-self: flex-start; }
</style>
