<script lang="ts">
  import { onMount, untrack } from 'svelte'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { countdownChannel, type Settings } from '../core/countdown-editor.ts'
  import { targetText } from '../core/countdown-sheet.ts'
  import { firstRead, type Keys, type Waiting } from '../core/first-read.ts'
  import { now, session } from '../shell/runtime.ts'
  import FirstRead from './FirstRead.svelte'

  let { keys, available, managing, manage }: {
    /** There is one of these for each session. The next session gets a button and an editor of its own. */
    keys: Keys; available: boolean; managing: boolean; manage: (open: boolean) => void
  } = $props()
  // Capture once, before either the read or the optional editor import.
  const { epoch, back } = untrack(() => keys)
  const live = session.state
  let mounted = false
  const active = $derived(available && $live.epoch === epoch &&
    $live.phase === 'live' && $live.available && !$live.stale && cardEpoch() === epoch)
  const channel = countdownChannel(epoch, () => mounted && active ? cardEpoch() : undefined, cardRequest)
  // Until the read has said it, and while the connection is away, the button holds its place, grey: it would
  // push the sheet down later.
  let allowed = $state.raw(false)
  let waiting = $state.raw<Waiting>('')
  let first: ReturnType<typeof firstRead> | undefined
  let failed = $state.raw(false)
  let opening = $state.raw(false)
  let initial = $state.raw<Settings>()
  let CountdownEditor = $state.raw<typeof import('./CountdownEditor.svelte').default>()

  onMount(() => {
    mounted = true
    return () => {
      mounted = false
      // A new session can replace this one in a single step. Its editor goes with it.
      manage(false)
    }
  })

  $effect(() => {
    if (!active || allowed) return
    const reading = first = firstRead(async () => {
      await channel.read()
      allowed = true
    }, next => waiting = next, back)
    return reading.close
  })

  $effect(() => {
    if (!active) manage(false)
  })

  async function open() {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !active || !allowed || opening) return
    opening = true
    failed = false
    try {
      CountdownEditor = (await import('./CountdownEditor.svelte')).default
      initial = await channel.read()
      manage(true)
    } catch {
      failed = true
    } finally {
      opening = false
    }
  }
</script>

{#if active && allowed}
  {#if managing && CountdownEditor && initial}
    <CountdownEditor {initial} {channel} when={target => targetText(target, $now)} close={() => { manage(false); initial = undefined }} />
  {/if}
{/if}
{#if available && !managing && waiting !== 'no'}
  <div class="row">
    <button type="button" class="chip manage" data-testid="countdown-manage" disabled={!active || !allowed || opening} onclick={open}>
      {opening ? 'Opening…' : 'Manage countdowns'}
    </button>
    {#if failed}<p class="muted" role="status">The editor did not open. Try again.</p>{/if}
    {#if !allowed}<FirstRead what="countdown settings" {waiting} again={() => first?.again()} />{/if}
  </div>
{/if}

<style>
  .row { flex: none; }
  .manage { flex: none; }
</style>
