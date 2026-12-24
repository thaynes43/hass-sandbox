<script lang="ts">
  import { onDestroy } from 'svelte'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { countdownChannel, type Settings } from '../core/countdown-editor.ts'
  import { targetText } from '../core/countdown-sheet.ts'
  import { holds, type Keys } from '../core/first-read.ts'
  import { now, session } from '../shell/runtime.ts'
  import FirstRead from './FirstRead.svelte'

  let { keys, available, managing, manage }: {
    /** Of the session. What is typed in the editor outlives it, and is sent only with the keys of the next one. */
    keys: Keys; available: boolean; managing: boolean; manage: (open: boolean) => void
  } = $props()
  const live = session.state
  // FirstRead reads before this is on the page.
  let mounted = true
  const active = $derived(available && holds(keys, $live))
  // Two sessions can have the same number. An answer counts only for the keys it was asked with.
  const channel = $derived.by(() => {
    const own = keys
    return countdownChannel(own.epoch, () => mounted && own === keys && active ? cardEpoch() : undefined, cardRequest)
  })
  // Until the read has said it, and while the connection is away, the button holds its place, grey: it would
  // push the sheet down later.
  let allowed = $derived((void keys, false))
  let refused = $derived((void keys, false))
  let failed = $state.raw(false)
  let opening = $state.raw(false)
  let initial = $state.raw<Settings>()
  /** What a later session read first. */
  let latest = $state.raw<Settings>()
  let CountdownEditor = $state.raw<typeof import('./CountdownEditor.svelte').default>()

  onDestroy(() => {
    mounted = false
    // This display only looks now. The editor goes, and what was typed in it.
    manage(false)
  })

  async function read() {
    latest = await channel.read()
    allowed = true
  }

  async function open() {
    if (import.meta.env.VITE_PANEL_CONTROLS !== '1' || !active || !allowed || opening) return
    opening = true
    failed = false
    try {
      CountdownEditor = (await import('./CountdownEditor.svelte')).default
      latest = undefined
      initial = await channel.read()
      manage(true)
    } catch {
      failed = true
    } finally {
      opening = false
    }
  }
</script>

{#if managing && CountdownEditor && initial}
  {@render first()}
  <CountdownEditor {initial} {latest} {channel} paused={!active || !allowed} when={target => targetText(target, $now)} close={() => { manage(false); initial = undefined }} />
{:else if available && !refused}
  <div class="row">
    <button type="button" class="chip manage" data-testid="countdown-manage" disabled={!active || !allowed || opening} onclick={open}>
      {opening ? 'Opening…' : 'Manage countdowns'}
    </button>
    {#if failed}<p class="muted" role="status">The editor did not open. Try again.</p>{/if}
    {@render first()}
  </div>
{/if}
{#snippet first()}
  {#key keys}
    {#if active && !allowed}<FirstRead what="countdown settings" {read} back={keys.back} refused={() => { refused = true; manage(false) }} />{/if}
  {/key}
{/snippet}

<style>
  .row { flex: none; }
  .manage { flex: none; }
</style>
