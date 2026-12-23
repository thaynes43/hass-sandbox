<script lang="ts">
  import { controls } from '../shell/controls.ts'
  import { entryButtons } from '../core/device-controls.ts'
  import Icon from '../shell/Icon.svelte'
  import type { Entry } from '../core/view-model.ts'

  let { entry }: { entry: Entry } = $props()
  const row = $derived(entryButtons($controls, entry))
  const intent = $derived(row?.next?.op)
  const feedback = $derived(row?.feedback)
  // Every display that shows a lock's request says so once the lock has been silent for this long.
  const asking = $derived(!!entry.pending && entry.pending !== 'error')
  let late = $state(false)
  $effect(() => {
    if (!asking) return
    const timeout = setTimeout(() => late = true, 10000)
    return () => {
      clearTimeout(timeout)
      late = false
    }
  })
  // Capture one gesture for one observed state. A stale handle is invalid even
  // when a later session reports the same target and action again.
  let request = $state.raw<{ item: Entry; op: string; invoke: () => void; until: number } | null>(null)
  $effect(() => {
    if (!request) return
    if (request.item !== entry || request.op !== intent) {
      request = null
      return
    }
    const timeout = setTimeout(() => request = null, 10000)
    return () => clearTimeout(timeout)
  })

  function arm(event: globalThis.MouseEvent, op: string) {
    const action = row?.next?.action
    if (!event.isTrusted || op !== intent || !action?.enabled) return
    request = { item: entry, op, invoke: action.invoke, until: performance.now() + 10000 }
  }

  function confirm(event: globalThis.MouseEvent) {
    if (!event.isTrusted) return
    const armed = request
    request = null
    if (armed?.item === entry && armed.op === intent && performance.now() < armed.until) armed.invoke()
  }
</script>

{#if row}
  {#if request?.item === entry && row.next && request.op === intent}
    <p role="status">{row.next.verb} {entry.label}?</p>
    <div class="entry-buttons">
      <!-- A second tap at the original position can only cancel, including Stop in the middle. -->
      <button type="button" class="chip" data-testid="entry-cancel"
        class:right={row.next === row.buttons.at(-1)} class:middle={intent === 'stop_door'}
        onclick={() => request = null}>Cancel</button>
      <button type="button" class="chip primary" data-testid="entry-confirm" onclick={confirm}>Confirm {row.next.verb.toLowerCase()}</button>
    </div>
  {:else}
    <p role="status">{#if feedback}{feedback.verb} · {feedback.note || (late ? 'Not confirmed yet' : 'Waiting for response…')}{/if}</p>
    <div class="entry-buttons">
      {#each row.buttons as button (button.op)}
        <button type="button" class="chip" data-op={button.op}
          data-testid={button === (row.next ?? row.busy) ? 'entry-action' : undefined}
          disabled={!button.action?.enabled} aria-busy={button === row.busy}
          class:busy={button === row.busy} class:current={button.current && button !== row.busy} onclick={event => arm(event, button.op)}>
          <Icon name={button.icon} />{button.verb}
        </button>
      {/each}
    </div>
  {/if}
{/if}

<style>
  p { margin-top: var(--entry-push, 0); min-height: 1.34em; font: 500 var(--entry-text, 15px)/1.34 var(--font); }
  .entry-buttons { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 6px; }
  .right { order: 1; }
  .middle { grid-column: span 2; }
  button.chip {
    min-height: var(--entry-tap, 48px); padding: 0 4px; gap: 0.3em; font: 500 var(--entry-text, 15px)/1.34 var(--font); white-space: normal;
    background: var(--high); color: var(--ink);
  }
  button :global(svg) { width: 1.34em; height: 1.34em; }
  button[data-op='stop_door'] :global(svg) { fill: currentColor; }
  button:disabled { color: var(--muted); }
  button.primary { background: var(--primary); color: var(--on-primary); }
  button.current { background: color-mix(in srgb, var(--attention) 60%, var(--surface)); color: var(--ink); }
  button.current[data-op='close_door'] { background: color-mix(in srgb, var(--moving) 55%, var(--surface)); }
  button.current[data-op='lock'] { background: color-mix(in srgb, var(--ok) 24%, var(--surface)); }
  button[aria-busy='true'] { background: var(--moving); color: var(--ink); }
</style>
