<script lang="ts">
  import { controls } from '../shell/controls.ts'
  import { entryFeedback, entryVerbs } from '../core/device-controls.ts'
  import type { Entry } from '../core/view-model.ts'

  let { entry }: { entry: Entry } = $props()
  const intent = $derived(entry.kind === 'lock'
    ? entry.state === 'locked' ? 'unlock' : 'lock'
    : entry.state === 'opening' || entry.state === 'closing' ? 'stop_door'
    : entry.state === 'closed' ? 'open_door' : 'close_door')
  const verb = $derived(entryVerbs[intent])
  const action = $derived($controls?.action(entry, intent))
  const feedback = $derived(entryFeedback($controls, entry))
  // Capture one gesture for one observed state. A stale handle is invalid even
  // when a later session reports the same target and action again.
  let request = $state.raw<{ item: Entry; invoke: () => void; until: number } | null>(null)
  $effect(() => {
    if (!request) return
    if (request.item !== entry || !action?.enabled) {
      request = null
      return
    }
    const timeout = setTimeout(() => request = null, 10000)
    return () => clearTimeout(timeout)
  })

  function arm(event: globalThis.MouseEvent) {
    if (!event.isTrusted) return
    if (action?.enabled) request = { item: entry, invoke: action.invoke, until: performance.now() + 10000 }
  }

  function confirm(event: globalThis.MouseEvent) {
    if (!event.isTrusted) return
    const armed = request
    request = null
    if (armed?.item === entry && action?.enabled && performance.now() < armed.until) armed.invoke()
  }
</script>

{#if feedback?.pending && !action?.enabled}
  <button type="button" class="chip" data-testid="entry-action" disabled aria-busy="true">
    {feedback.verb} · Waiting for response…
  </button>
{:else if action?.enabled}
  {#if feedback?.pending}<p role="status">{feedback.verb} · Waiting for response…</p>{/if}
  {#if request && request.item === entry}
    <p class="title" role="status">{verb} {entry.label}?</p>
    <div class="confirm">
      <button type="button" class="chip" data-testid="entry-cancel" onclick={() => request = null}>Cancel</button>
      <button type="button" class="chip" data-testid="entry-confirm" onclick={confirm}>Confirm {verb.toLowerCase()}</button>
    </div>
  {:else}
    <button type="button" class="chip" data-testid="entry-action" onclick={arm}>{verb}</button>
  {/if}
{/if}
{#if feedback?.note}<p role="status">{feedback.verb} · {feedback.note}</p>{/if}

<style>
  .confirm { display: flex; gap: 10px; flex-wrap: wrap; }
  .confirm .chip:last-child { background: var(--primary); color: var(--surface); }
  button { min-height: 48px; }
</style>
