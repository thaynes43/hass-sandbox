<script lang="ts">
  import { modeNames, type Mode, type Modes } from '../core/climate-range.ts'
  import type { Entry } from '../core/view-model.ts'
  import { devicePress } from './device-press.ts'

  let { entry, modes, enabled, setMode }: {
    entry: Entry
    modes: Modes
    enabled: boolean
    setMode: (entry: Entry, modes: Modes, action: Mode) => void
  } = $props()

  const { press, move, cancel, keyPress, invoke } = devicePress()

  function handle(item: Entry, reading: Modes, mode: Mode) {
    return () => setMode(item, reading, mode)
  }
</script>

<div class="modes" role="group" aria-label="{entry.label} mode">
  {#each modes.choices as mode (mode)}
    {@const submit = handle(entry, modes, mode)}
    <button type="button" class="chip" data-testid="climate-mode-{mode}"
      aria-pressed={entry.state === mode} disabled={!enabled || entry.state === mode}
      onpointerdown={event => press(event, submit)} onpointermove={move} onpointercancel={cancel}
      onkeydown={event => keyPress(event, submit)} onblur={cancel}
      onclick={event => invoke(event, submit)}>{modeNames[mode]}</button>
  {/each}
</div>

<style>
  .modes { display: flex; flex-wrap: wrap; gap: 8px; }
  button { flex: 1 0 auto; min-height: 52px; padding: 0 12px; background: var(--high); touch-action: pan-y; font: 500 19px/1.2 var(--font); }
  button[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); opacity: 1; box-shadow: inset 0 0 0 2px var(--primary); }
  /* Heat and Cool say it with their own strong colors; a ring in the primary would only blur their edge. */
  [data-testid$='heat'][aria-pressed='true'] { background: var(--warm); color: var(--surface); box-shadow: none; }
  [data-testid$='-cool'][aria-pressed='true'] { background: var(--cool); color: var(--surface); box-shadow: none; }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
</style>
