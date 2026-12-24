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
  const offers = $derived(row?.buttons.filter(button => button.action?.enabled) ?? [])
  // A lock that may stand either way offers both keys. A string, so that only a real change of them counts.
  const keys = $derived(offers.map(button => button.op).join())
  const feedback = $derived(row?.feedback)
  // Home Assistant drops a command to a lock it cannot reach, so that one has no key to press.
  const known = $derived(entry.state === 'unknown' ? 'May be locked or unlocked' :
    entry.state === null || entry.state === 'unavailable' ? 'Cannot be reached' : '')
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
  const press = () => {
    if (held) hold(); else stale = false
    if (early) clearTimeout(soon)
  }
  const lift = () => {
    if (stale) hold()
    if (early) settle()
  }
  let shown = untrack(() => keys)
  $effect(() => {
    if (shown !== keys) hold()
    shown = keys
  })
  // With two keys on offer, each place confirms only its own key, and a change of mind taps Cancel. A double
  // tap must not confirm either, so Confirm takes a tap only a second after the last finger has left the row.
  let early = $state.raw(false)
  let soon: ReturnType<typeof setTimeout> | undefined
  function settle() {
    early = true
    clearTimeout(soon)
    soon = setTimeout(() => early = false, 1000)
  }
  $effect(() => () => {
    clearTimeout(wait)
    clearTimeout(soon)
  })
  // Capture one gesture for one observed state. A stale handle is invalid even
  // when a later session reports the same target and action again.
  const live = session.state
  let request = $state.raw<Question | null>(null)
  const choice = $derived(offers.find(button => button.op === request?.op))
  const asked = $derived(request && stands(request, entry, choice?.op, $live.epoch) ? request : null)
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
    const action = offers.find(button => button.op === op)?.action
    if (!event.isTrusted || !action || (held && op !== 'stop_door')) return
    if (offers.length > 1) settle(); else early = false
    request = { item: entry, op, epoch: $live.epoch, invoke: action.invoke, until: performance.now() + 10000 }
  }

  function confirm(event: globalThis.MouseEvent) {
    if (!event.isTrusted || early) return
    const armed = asked
    // Stop goes out on the newest reading; the handle from the first tap ended with the report after it.
    const invoke = armed?.op === 'stop_door' ? choice?.action?.invoke : armed?.invoke
    request = null
    if (armed && performance.now() < armed.until) invoke?.()
  }
</script>

{#if row}
  <p role="status">{#if asked && choice}{choice.verb} {entry.label}?{:else if feedback}{feedback.verb} · {feedback.note || (late ? 'Not confirmed yet' : 'Waiting for response…')}{:else if entry.kind === 'lock'}{known}{/if}</p>
  <!-- A key that is off gets no click, but a tap on it counts, so the row listens. -->
  <div class="entry-buttons" role="presentation" onpointerdown={press} onpointerup={lift} onpointercancel={lift}>
    {#if asked && choice}
      <!-- A second tap at the original position can only cancel, including Stop in the middle. With two keys on
        offer, the place of the other one cancels. -->
      <button type="button" class="chip" data-testid="entry-cancel"
        class:right={(choice === row.buttons.at(-1)) !== offers.length > 1} class:middle={choice.op === 'stop_door'}
        onclick={() => request = null}>Cancel</button>
      <button type="button" class="chip primary" data-testid="entry-confirm" aria-disabled={early} onclick={confirm}>Confirm {choice.verb.toLowerCase()}</button>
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
  button.primary:not([aria-disabled='true']) { background: var(--primary); color: var(--on-primary); }
  /* An open door's or unlocked lock's key keeps its shape on the amber card that tells it (AccessDetail). */
  button.current { background: light-dark(color-mix(in srgb, var(--attention) 88%, var(--on-attention)), var(--attention)); color: var(--ink); }
  button.current[data-op='close_door'] { background: color-mix(in srgb, var(--moving) 55%, var(--surface)); }
  button.current[data-op='lock'] { background: color-mix(in srgb, var(--ok) 24%, var(--surface)); }
  button[aria-busy='true'] { background: var(--moving); color: var(--ink); }
</style>
