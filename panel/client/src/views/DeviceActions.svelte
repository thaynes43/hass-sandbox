<script lang="ts">
  import { devicePress } from './device-press.ts'
  import type { Entry } from '../core/view-model.ts'
  import { controls } from '../shell/controls.ts'

  // `held` keeps the buttons in place, grey, while what they would change is being read.
  let { entry, held }: { entry: Entry; held?: boolean } = $props()
  const buttons = $derived($controls?.adjustments(entry) ?? [])
  const pending = $derived(buttons.some(button => button.pending))
  // The sheet of a thermostat says itself that a change waits or is not confirmed, as it does for its other keys.
  const climate = $derived(entry.kind === 'climate')
  const note = $derived(buttons.find(({ note }) => note && !(climate && /confirm/.test(note)))?.note)
  const { press, move, cancel, keyPress, invoke } = devicePress()
</script>

{#if buttons.length}
  <div class="actions" aria-busy={pending}>
    {#each buttons as button (button.id)}
      {@const what = button.id.startsWith('volume') ? 'Volume ' : climate ? 'Target ' : ''}
      <button type="button" class="chip" data-testid={button.id} aria-label={what + button.label + ' ' + entry.label}
        disabled={held || !button.enabled} aria-busy={button.pending}
        onpointerdown={event => press(event, button.invoke)} onpointermove={move} onpointercancel={cancel}
        onkeydown={event => keyPress(event, button.invoke)} onblur={cancel}
        onclick={event => invoke(event, button.invoke)}>{button.label}</button>
    {/each}
  </div>
  {#if pending && !climate || note}<p class="muted" role="status">{pending ? entry.kind === 'scene' ? 'Activating…' : 'Updating…' : note}</p>{/if}
{/if}

<style>
  .actions { display: flex; flex-wrap: wrap; flex: none; gap: 10px; }
  .actions button { flex: 1; min-height: 56px; min-width: 84px; padding: 0 14px; touch-action: pan-y; font: 500 19px/1.2 var(--font); }
  .actions button:enabled { background: var(--selected); color: var(--on-selected); }
  .actions button:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
</style>
