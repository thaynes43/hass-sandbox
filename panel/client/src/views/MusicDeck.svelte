<script lang="ts">
  import type { Operation, Player, Sheet } from '../core/music-sheet.ts'
  import Icon from '../shell/Icon.svelte'
  import { devicePress } from './device-press.ts'
  import VolumeSlider from './VolumeSlider.svelte'

  // One row of controls for the Home card and the Music sheet. A press shows at once what
  // was asked, and pulses until the speaker itself reports it.
  let { player, view, act, preview, wake }: {
    player: Player
    view: Sheet
    act: (player: Player, op: Operation, percent?: number, since?: number) => void
    preview: (text: string) => void
    wake?: () => void
  } = $props()
  const { press, move, cancel, keyPress, invoke } = devicePress()
  const can = (op: Operation) => player.actions.includes(op)
  // The operation is the one under the finger as it lands, whatever the key says when it lifts.
  const run = (op: Operation) => () => act(player, op)
  function down(event: globalThis.PointerEvent, op: Operation) {
    wake?.()
    press(event, run(op))
  }
  const playing = $derived(view.pending === 'play' || (view.pending !== 'pause' && ['playing', 'buffering'].includes(player.state)))
  const muted = $derived(view.pending === 'mute' || (view.pending !== 'unmute' && player.muted === true))
</script>

{#snippet key(op: Operation, icon: string, label: string, id: string)}
  <button type="button" class={id} data-testid="music-{id}" data-operation={op} aria-label="{label} {player.label}"
    disabled={!can(op)} aria-busy={view.pending === op}
    onpointerdown={event => down(event, op)} onpointermove={move} onpointercancel={cancel} onblur={cancel}
    onkeydown={event => keyPress(event, run(op))} onclick={event => invoke(event, run(op))}><Icon name={icon} /></button>
{/snippet}

<div class="deck">
  {@render key('previous', 'track-back', 'Previous track,', 'previous')}
  {@render key(can('pause') ? 'pause' : 'play', playing ? 'pause' : 'play', can('pause') ? 'Pause' : 'Play', 'toggle')}
  {@render key('next', 'track-next', 'Next track,', 'next')}
  {@render key(can('unmute') ? 'unmute' : 'mute', muted ? 'muted' : 'volume', can('unmute') ? 'Unmute' : 'Mute', 'mute')}
  <VolumeSlider {player} {view} {preview} {wake} send={(percent, since) => act(player, 'volume', percent, since)} />
</div>

<style>
  .deck {
    --key: 48px;
    --knob: 20px;
    grid-area: 3 / 1 / 4 / 3;
    display: grid;
    grid-template-columns: repeat(4, minmax(var(--key), 1.2fr)) minmax(0, 4fr);
    align-items: center;
    gap: 4px;
  }
  /* The whole key takes a touch. Its painted shape stays a little smaller, so two rows can meet. */
  button {
    display: grid;
    place-items: center;
    min-width: 0;
    min-height: 0;
    height: var(--key);
    border: 3px solid transparent;
    border-inline: 0;
    border-radius: var(--pill);
    background: color-mix(in srgb, var(--ink) 9%, transparent) padding-box;
  }
  button :global(svg) { width: calc(var(--key) / 2); height: calc(var(--key) / 2); }
  button :global(path:is([data-icon='play'], [data-icon^='track'])) { fill: currentColor; }
  .toggle { background-color: var(--selected); color: var(--on-selected); }
  .toggle :global([data-icon='pause']) { stroke-width: 4; }
  .mute[data-operation='unmute'] { background-color: var(--attention); color: var(--on-attention); }
  button:active:enabled { background-color: var(--primary); color: var(--on-primary); }
  /* Off at once, but grey only with the notice that says why, so a quick way back Home does not flicker. */
  button:disabled { opacity: .4; transition: opacity 0s 1s; }
  button:focus-visible { outline: 3px solid var(--primary); outline-offset: -4px; }
  [aria-busy='true'] { animation: asked .6s ease-in-out infinite alternate; }
  @keyframes asked { to { opacity: .55; } }
</style>
