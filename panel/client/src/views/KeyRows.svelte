<script lang="ts" module>
  /** `more` is what few keys need: fixed arguments, a drawing, whether it is on, and that it cannot be pressed. */
  export type Key = [value: string, label: string, more?: { with?: Record<string, number | boolean>; draw?: string; on?: boolean; off?: boolean }]
  /** With `op` the row is one choice, and `now` is where the device is. Without it each key is a command of its own. */
  export interface KeyRow { op?: string; name?: string; now?: string | null; tile?: boolean; all: Key[] }
</script>

<script lang="ts" generics="Row extends KeyRow">
  import type { Snippet } from 'svelte'
  import { devicePress } from './device-press.ts'

  // The rows of keys that a device offers. Words, order, drawings and what can be pressed come finished from
  // the gateway. This draws them and says what was pressed. Whoever mounts it knows how that is sent.
  let { rows, of, asked, drawing, press: send }: {
    rows: readonly Row[]
    /** The device's own name, for the spoken name of a row. */
    of: string
    /** By `op`, or by the key where a row has none: what was asked and is not reported yet. */
    asked?: Partial<Record<string, string>>
    /** Draws the path of a key that has one. */
    drawing?: Snippet<[path: string]>
    press(row: Row, value: string, more: Key[2]): void
  } = $props()
  const { press, move, cancel, keyPress, invoke } = devicePress()
  /** Arguments, so that it keeps what it was made with. A closure in the markup reads the row as it is when the finger lifts. */
  const hold = (row: Row, value: string, more: Key[2]) => () => send(row, value, more)
</script>

{#each rows as row, at (row.op ?? at)}
  <div class="keys" role="group" aria-label={row.name ? `${row.name} of ${of}` : of}>
    {#if row.name}<span class="muted">{row.name}</span>{/if}
    <div>
      {#each row.all as [value, label, more] (value)}
        {@const wanted = asked?.[row.op ?? value]}
        {@const on = row.op ? (wanted ?? row.now) === value : more?.on}
        <!-- The row that was under the finger, also when a newer reading replaces it before the click. -->
        {@const act = hold(row, value, more)}
        <button type="button" class="chip" class:tint={on} data-testid={(row.op ? row.op + '-' : '') + value}
          aria-pressed={on} aria-busy={wanted === value} disabled={more?.off}
          onpointerdown={event => press(event, act)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
          onkeydown={event => keyPress(event, act)} onclick={event => invoke(event, act)}>
          {#if more?.draw}{@render drawing?.(more.draw)}{/if}{label}
        </button>
      {/each}
    </div>
  </div>
{/each}

<style>
  .keys { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .keys > span { flex: 0 0 62px; font: 400 17px/22px var(--font); }
  /* Equal keys on one line, and on as many lines as a long row needs. */
  .keys > div { flex: 1; display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; min-width: 0; }
  button { min-width: 0; min-height: 52px; padding: 4px 6px; border-radius: 18px; font: 500 18px/1.15 var(--font); text-align: center; white-space: normal; overflow-wrap: anywhere; touch-action: pan-y; }
  button:not(.tint) { background: var(--high); }
  button[aria-busy='true'] { background: color-mix(in oklab, var(--selected) 55%, var(--high)); color: var(--ink); }
  button:disabled { opacity: .5; }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
</style>
