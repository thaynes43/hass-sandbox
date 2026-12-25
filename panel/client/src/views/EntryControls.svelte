<script lang="ts">
  import { untrack } from 'svelte'
  import { controls } from '../shell/controls.ts'
  import { garageName } from '../core/access-view.ts'
  import { entryButtons } from '../core/device-controls.ts'
  import { session } from '../shell/runtime.ts'
  import Icon from '../shell/Icon.svelte'
  import { send, stands, type Question } from './entry-question.ts'
  import type { Entry } from '../core/view-model.ts'

  /** `about` is what a garage door's line says while there is nothing to ask or to tell. */
  let { entry, about }: { entry: Entry; about?: string } = $props()
  // A garage door asks on a line of its own above the keys, and its Confirm is always there, where no key ever is.
  const door = $derived(entry.kind === 'cover')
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
  // The keys go with the link, and with them what they said. A command that was under way then says so until it is back.
  let sent = $state.raw('')
  $effect(() => {
    if (row) sent = row.buttons.find(button => button.action?.pending)?.verb ?? ''
  })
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
    if (performance.now() < ready) ready = Infinity
  }
  const lift = () => {
    if (stale) hold()
    if (early) settle()
    if (ready === Infinity) ready = performance.now() + 400
  }
  let shown = untrack(() => keys)
  $effect(() => {
    if (shown !== keys) hold()
    shown = keys
  })
  // A lock has only the places of its keys. With two on offer, each place confirms only its own key, and a change
  // of mind taps Cancel. A double tap must not confirm either, so Confirm takes a tap only a second after the last
  // finger has left the row.
  let early = $state.raw(false)
  let soon: ReturnType<typeof setTimeout> | undefined
  function settle() {
    early = true
    clearTimeout(soon)
    soon = setTimeout(() => early = false, 1000)
  }
  // A door's Confirm has a spot of its own. For "Open?" and "Close?" it takes no tap for the first 0.4 s, nor
  // until a finger that is there by then has left it that long: that finger was there before the question.
  let ready = 0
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
  // While "Open?" or "Close?" is on screen for a moving door, Stop stays where it is, live.
  const stoppable = $derived(door && request?.op !== 'stop_door' && offers.some(button => button.op === 'stop_door'))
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

  // Between the question and Confirm the link or the grants may have changed. Whoever confirmed is told that nothing left.
  let unsent = $state.raw(false)
  $effect(() => {
    if (!unsent) return
    const timeout = setTimeout(() => unsent = false, 10000)
    return () => clearTimeout(timeout)
  })
  const told = $derived(unsent ? 'Not sent. Try again.' : row || $controls?.live || !sent ? '' : sent + ' · Connection lost')

  function arm(event: globalThis.MouseEvent, op: string) {
    const action = offers.find(button => button.op === op)?.action
    if (!event.isTrusted || !action || (held && op !== 'stop_door')) return
    if (!door && offers.length > 1) settle(); else early = false
    ready = door && op !== 'stop_door' ? performance.now() + 400 : 0
    unsent = false
    request = { item: entry, op, epoch: $live.epoch, invoke: action.invoke, until: performance.now() + 10000 }
  }

  function confirm(event: globalThis.MouseEvent) {
    if (!event.isTrusted || early || performance.now() < ready) return
    const armed = asked
    unsent = !(armed && performance.now() < armed.until && send(armed, entry, $live.epoch, choice?.action?.invoke))
    request = null
    if (unsent) hold()
  }
</script>

{#snippet says()}{#if asked && choice}{choice.verb} {door ? garageName(entry) : entry.label}?{:else if told}{told}{:else if row?.again}Still moving. Stop again, or use the wall button.{:else if feedback}{feedback.verb} · {feedback.note || (late ? 'Not confirmed yet' : 'Waiting for response…')}{:else if !door}{known}{/if}{/snippet}
{#snippet cancel(right?: boolean)}
  <button type="button" class="chip" data-testid="entry-cancel" class:right onclick={() => request = null}>Cancel</button>
{/snippet}
{#snippet sure()}
  <button type="button" class="chip primary" data-testid="entry-confirm" aria-disabled={early} onclick={confirm}>Confirm {choice?.verb.toLowerCase()}</button>
{/snippet}

{#if door}
  <div class="entry-ask" role="presentation" onpointerdown={press} onpointerup={lift} onpointercancel={lift}>
    {#if !asked && !told && !feedback}<p>{about}</p>{/if}
    <p role="status">{@render says()}</p>
    {#if asked}{@render sure()}{/if}
  </div>
{:else if row || told}
  <p role="status">{@render says()}</p>
{/if}
{#if row}
  <!-- A key that is off gets no click, but a tap on it counts, so the row listens. -->
  <div class="entry-buttons" role="presentation" onpointerdown={press} onpointerup={lift} onpointercancel={lift}>
    {#if asked && choice && !stoppable}
      <!-- A second tap at the original position can only cancel. With two keys on offer, the place of a lock's
        other one cancels. A door's whole row does. -->
      {@render cancel((choice === row.buttons.at(-1)) !== offers.length > 1)}
      {#if !door}{@render sure()}{/if}
    {:else}
      {#each row.buttons as button (button.op)}
        {#if asked && button.op !== 'stop_door'}{@render cancel()}{:else}
        <button type="button" class="chip" data-op={button.op}
          data-testid={button === (row.next ?? row.busy) ? 'entry-action' : undefined}
          disabled={!button.action?.enabled} aria-disabled={held && button.op !== 'stop_door'} aria-busy={button === row.busy}
          class:primary={row.again && button.op === 'stop_door'} class:busy={button === row.busy} class:current={button.current && button !== row.busy} onclick={event => arm(event, button.op)}>
          <Icon name={button.icon} />{button.verb}
        </button>
        {/if}
      {/each}
    {/if}
  </div>
{/if}

<style>
  p { margin-top: var(--entry-push, 0); min-height: 1.34em; font: 500 var(--entry-text, 15px)/1.34 var(--font); }
  .entry-buttons { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); gap: 6px; }
  .right { order: 1; }
  /* Two lines of text fit beside Confirm, and a longer name ends in dots: nothing here moves a key. */
  .entry-ask { display: flex; align-items: center; gap: 6px; height: var(--entry-tap, 48px); margin: var(--entry-push, 0) 0 6px; }
  .entry-ask p {
    display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden;
    margin: 0; min-height: 0; font: 500 var(--entry-text, 18px)/1.3 var(--font);
  }
  .entry-ask button { flex: 0 0 calc(50% - 3px); margin-left: auto; }
  button.chip {
    min-height: var(--entry-tap, 48px); padding: 0 4px; gap: 0.3em; font: 500 var(--entry-text, 15px)/1.34 var(--font); white-space: normal;
    background: var(--high); color: var(--ink);
  }
  button :global(svg) { width: 1.34em; height: 1.34em; }
  button[data-op='stop_door'] :global(svg) { fill: currentColor; }
  button:disabled, button[aria-disabled='true'] { color: var(--muted); }
  button.primary:not([aria-disabled='true']) { background: var(--primary); color: var(--on-primary); }
  /* An open door's or unlocked lock's key keeps its shape on the amber card that tells it (AccessDetail). */
  button.current { background: light-dark(color-mix(in srgb, var(--attention) 88%, var(--on-attention)), var(--attention)); color: var(--ink); box-shadow: inset 0 0 0 2px var(--primary); }
  /* A closed door is as safe as a locked lock, and is marked the same way in the theme's own color. */
  button.current:is([data-op='close_door'], [data-op='lock']) { background: color-mix(in srgb, var(--ok) 24%, var(--surface)); }
  button[aria-busy='true'] { background: var(--moving); color: var(--ink); }
</style>
