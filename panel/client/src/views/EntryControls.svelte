<script lang="ts">
  import { untrack } from 'svelte'
  import { controls } from '../shell/controls.ts'
  import { entryButtons } from '../core/device-controls.ts'
  import { session } from '../shell/runtime.ts'
  import Icon from '../shell/Icon.svelte'
  import { stands, type Question } from './entry-question.ts'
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
  // Once a question ends by itself, or a report changes the keys, the next tap was meant for what was there
  // before. Every key that starts something then waits for 1.5 s without a tap on the row. Stop never waits.
  let held = $state.raw(false)
  // A finger that went down before the change belongs to what was there then, however long it rests.
  let stale = false
  let wait: ReturnType<typeof setTimeout> | undefined
  function hold() {
    held = stale = true
    clearTimeout(wait)
    wait = setTimeout(() => held = false, 1500)
  }
  const press = () => { if (held) hold(); else stale = false }
  const lift = () => { if (stale) hold() }
  let shown = untrack(() => intent)
  $effect(() => {
    if (shown !== intent) hold()
    shown = intent
  })
  $effect(() => () => clearTimeout(wait))
  // Capture one gesture for one observed state. A stale handle is invalid even
  // when a later session reports the same target and action again.
  const live = session.state
  let request = $state.raw<Question | null>(null)
  const asked = $derived(request && stands(request, entry, intent, $live.epoch) ? request : null)
  // `asked` stays the same object through a moving door's reports, so they don't restart the time limit.
  $effect(() => {
    if (!request) return
    function end() {
      request = null
      hold()
    }
    if (!asked) return end()
    const timeout = setTimeout(end, 10000)
    return () => clearTimeout(timeout)
  })

  function arm(event: globalThis.MouseEvent, op: string) {
    const action = row?.next?.action
    if (!event.isTrusted || op !== intent || !action?.enabled || (held && op !== 'stop_door')) return
    request = { item: entry, op, epoch: $live.epoch, invoke: action.invoke, until: performance.now() + 10000 }
  }

  function confirm(event: globalThis.MouseEvent) {
    if (!event.isTrusted) return
    const armed = asked
    // Stop goes out on the newest reading; the handle from the first tap ended with the report after it.
    const invoke = armed?.op === 'stop_door' ? row?.next?.action?.invoke : armed?.invoke
    request = null
    if (armed && performance.now() < armed.until) invoke?.()
  }
</script>

{#if row}
  <p role="status">{#if asked && row.next}{row.next.verb} {entry.label}?{:else if feedback}{feedback.verb} · {feedback.note || (late ? 'Not confirmed yet' : 'Waiting for response…')}{/if}</p>
  <!-- A key that is off gets no click, but a tap on it counts, so the row listens. -->
  <div class="entry-buttons" role="presentation" onpointerdown={press} onpointerup={lift}>
    {#if asked && row.next}
      <!-- A second tap at the original position can only cancel, including Stop in the middle. -->
      <button type="button" class="chip" data-testid="entry-cancel"
        class:right={row.next === row.buttons.at(-1)} class:middle={intent === 'stop_door'}
        onclick={() => request = null}>Cancel</button>
      <button type="button" class="chip primary" data-testid="entry-confirm" onclick={confirm}>Confirm {row.next.verb.toLowerCase()}</button>
    {:else}
      {#each row.buttons as button (button.op)}
        <button type="button" class="chip" data-op={button.op}
          data-testid={button === (row.next ?? row.busy) ? 'entry-action' : undefined}
          disabled={!button.action?.enabled} aria-disabled={held && button.op !== 'stop_door'} aria-busy={button === row.busy}
          class:busy={button === row.busy} class:current={button.current && button !== row.busy} onclick={event => arm(event, button.op)}>
          <Icon name={button.icon} />{button.verb}
        </button>
      {/each}
    {/if}
  </div>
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
  button:disabled, button[aria-disabled='true'] { color: var(--muted); }
  button.primary { background: var(--primary); color: var(--on-primary); }
  button.current { background: color-mix(in srgb, var(--attention) 60%, var(--surface)); color: var(--ink); }
  button.current[data-op='close_door'] { background: color-mix(in srgb, var(--moving) 55%, var(--surface)); }
  button.current[data-op='lock'] { background: color-mix(in srgb, var(--ok) 24%, var(--surface)); }
  button[aria-busy='true'] { background: var(--moving); color: var(--ink); }
</style>
