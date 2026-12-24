<script lang="ts" generics="Row extends KeyRow">
  import type { Snippet } from 'svelte'
  import type { Key, KeyRow } from '../core/device-keys.ts'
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

{#snippet keys(row: Row)}
    <div>
      <!-- By place: when Play turns into Pause it is still the key under the finger. -->
      {#each row.all as [value, label, more], place (place)}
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
{/snippet}

{#each rows as row, at (row.op ?? at)}
  {#if row.fold}
    <!-- A long list opens under its name, which also says where the device is. -->
    <details ontoggle={event => event.currentTarget.open && event.currentTarget.scrollIntoView({ block: 'nearest' })}>
      <summary class="chip">{row.name}<span class="muted">{row.all.find(([value]) => value === row.now)?.[1]}</span></summary>
      {@render keys(row)}
    </details>
  {:else}
    <div class="keys" role="group" aria-label={row.name ? `${row.name} of ${of}` : of}>
      {#if row.name}<span class="muted">{row.name}</span>{/if}
      {@render keys(row)}
    </div>
  {/if}
{/each}

<style>
  .keys { display: flex; align-items: center; gap: 8px; min-width: 0; }
  .keys > span { flex: 0 0 70px; font: 400 17px/22px var(--font); }
  /* Equal keys on one line, and on as many lines as a long row needs. */
  div > div, details > div { flex: 1; display: grid; grid-template-columns: repeat(auto-fit, minmax(96px, 1fr)); gap: 8px; min-width: 0; }
  /* A long list has long names, and stands last: opened, it pushes nothing away and the note stays above it. */
  details { order: 1; }
  details > div { grid-template-columns: repeat(auto-fit, minmax(168px, 1fr)); }
  summary { display: flex; align-items: center; justify-content: space-between; gap: 16px; min-height: 52px; padding: 4px 18px; border-radius: 18px; background: var(--high); font: 500 18px/1.15 var(--font); cursor: pointer; }
  summary::after { content: ''; flex: none; width: 9px; height: 9px; margin: -5px 4px 0 auto; border: solid; border-width: 0 2.5px 2.5px 0; rotate: 45deg; }
  summary > span { flex: 1; text-align: right; }
  details[open] > summary { margin-bottom: 8px; }
  details[open] > summary::after { margin-top: 5px; rotate: 225deg; }
  button { min-width: 0; min-height: 52px; padding: 4px 6px; border-radius: 18px; font: 500 18px/1.15 var(--font); text-align: center; white-space: normal; overflow-wrap: anywhere; touch-action: pan-y; }
  button:not(.tint) { background: var(--high); }
  /* The chosen key is ringed too: in some palettes its tint is close to its neighbours'. */
  button[aria-pressed='true'] { box-shadow: inset 0 0 0 2px var(--primary); }
  button[aria-busy='true'] { background: color-mix(in oklab, var(--selected) 55%, var(--high)); color: var(--ink); }
  button:disabled { opacity: .5; }
  :is(button, summary):focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
</style>
