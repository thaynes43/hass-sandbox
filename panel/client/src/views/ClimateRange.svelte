<script lang="ts">
  import { endpoints, type Step, type Targets } from '../core/climate-range.ts'
  import type { Entry } from '../core/view-model.ts'
  import { devicePress } from './device-press.ts'

  let { entry, range, enabled, step }: {
    entry: Entry
    range: Targets
    enabled: boolean
    step: (entry: Entry, range: Targets, action: Step) => void
  } = $props()

  const { press, move, cancel, keyPress, invoke } = devicePress()

  // Bind a gesture to the original entry and server choices, including while
  // a live update replaces them between pointerdown and click.
  function handle(item: Entry, pair: Targets, action: Step) {
    return () => { if (enabled && item === entry && pair === range) step(item, pair, action) }
  }
</script>

<div class="steps">
  {#each endpoints as endpoint (endpoint.label)}
    <span class="muted">{endpoint.label}</span>
    {#each [endpoint.down, endpoint.up] as action (action)}
      {@const value = range.choices[action]}
      {@const direction = action === endpoint.down ? 'Lower' : 'Raise'}
      {@const submit = handle(entry, range, action)}
      <button type="button" class="chip" data-testid="climate-{action}"
        aria-label="{direction} {endpoint.label.toLowerCase()} target{value === undefined ? '' : ` to ${value}°`} for {entry.label}"
        disabled={!enabled || value === undefined}
        onpointerdown={event => press(event, submit)} onpointermove={move} onpointercancel={cancel}
        onkeydown={event => keyPress(event, submit)} onblur={cancel}
        onclick={event => invoke(event, submit)}>
        {action === endpoint.down ? '↓' : '↑'} {value === undefined ? '' : `${value}°`}
      </button>
    {/each}
  {/each}
</div>

<style>
  .steps {
    display: grid;
    grid-template-columns: auto repeat(2, minmax(0, 1fr));
    align-items: center;
    gap: 8px 12px;
  }

  button {
    min-height: 52px;
    padding: 0 8px;
    touch-action: pan-y;
    font: 500 19px/1.2 var(--font);
  }

  button:enabled { background: var(--selected); color: var(--on-selected); }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
</style>
