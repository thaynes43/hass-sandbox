<script lang="ts">
  import { onMount } from 'svelte'
  import type { DeviceControls } from '../core/device-controls.ts'
  import type { Entry } from '../core/view-model.ts'
  import { devicePress } from './device-press.ts'

  // Beside the Home card, not in it: a press here never opens the detail. Mounted only while Home itself
  // is the view. The binding loads then, on a control build. A read-only build shows and loads nothing.
  type Playback = ReturnType<DeviceControls['playback']>
  let { entry, report }: { entry: Entry; report: (action: Playback) => void } = $props()
  let controls = $state.raw<DeviceControls>()
  const action = $derived(controls?.playback(entry))
  onMount(() => {
    let stop: (() => void) | undefined
    let ended = false
    if (import.meta.env.VITE_PANEL_CONTROLS === '1') {
      void import('../shell/controls.ts').then((module) => {
        if (!ended) stop = module.controls.subscribe((value) => (controls = value))
      }, () => {})
    }
    return () => {
      ended = true
      stop?.()
      report(undefined)
    }
  })
  // The card keeps room for the button and shows a refusal.
  $effect(() => report(action))
  const { press, move, cancel, keyPress, invoke } = devicePress()
</script>

{#if action}
  <button type="button" class="playback" data-testid="music-toggle" data-operation={action.operation}
    aria-label="{action.operation === 'pause' ? 'Pause' : 'Play'} {entry.label}"
    disabled={!action.enabled} aria-busy={action.pending}
    onpointerdown={event => press(event, action?.invoke)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, action?.invoke)} onclick={event => invoke(event, action?.invoke)}>
    <span class={action.operation}></span>
  </button>
  <span class="told" role="status">{action.pending ? 'Updating…' : action.note}</span>
{/if}

<style>
  .playback {
    position: relative;
    display: grid;
    grid-area: 1 / 1;
    place-items: center;
    place-self: center end;
    width: 56px;
    height: 56px;
    margin-right: 14px;
    border-radius: 50%;
    background: var(--selected);
    color: var(--on-selected);
    touch-action: manipulation;
  }
  .playback:disabled { opacity: 0.6; }
  .playback:focus-visible { outline: 3px solid var(--primary); outline-offset: 2px; }
  .playback > span { width: 20px; height: 22px; background: currentColor; }
  .playback > .play { margin-left: 4px; clip-path: polygon(0 0, 100% 50%, 0 100%); }
  .playback > .pause { clip-path: polygon(0 0, 35% 0, 35% 100%, 65% 100%, 65% 0, 100% 0, 100% 100%, 0 100%); }
  .told { position: absolute; clip-path: inset(50%); }
</style>
