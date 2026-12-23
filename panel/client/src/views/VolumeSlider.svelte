<script lang="ts">
  import { homeEpoch } from '../core/card-epoch.ts'
  import type { Player, Sheet } from '../core/music-sheet.ts'
  import type { volumeDrag } from '../core/music-volume.ts'
  import { firstTouch } from './device-press.ts'

  // The level follows the finger, then stays at the level asked for, marked as unconfirmed,
  // until the speaker reports one. It never claims a change by itself.
  let { player, view, send, preview }: {
    player: Player
    view: Sheet
    send: (percent: number) => void
    preview: (text: string) => void
  } = $props()
  let draft = $state.raw<number | null>(null)
  const touch = firstTouch(async () => (await import('../core/music-volume.ts')).volumeDrag(value => {
    draft = value
    preview(value === null ? '' : `Volume ${value}%`)
  }), state => {
    if (state === 'failed') preview('Not sent · try again')
  })
  const pending = $derived(view.pending === 'volume')
  const volume = $derived({ value: player.percent ?? 0, enabled: player.actions.includes('volume'), pending: view.sending, invoke: send })
  const shown = $derived(draft ?? (pending ? view.wanted : undefined) ?? volume.value)

  // The gesture begins before its code is there. Each step of it waits, and is then done in order.
  let touched = false
  function pass(step: (drag: ReturnType<typeof volumeDrag>) => void, begins = false) {
    const at = homeEpoch()
    touched ||= begins
    if (touched) void touch.press(step, () => homeEpoch() === at)
  }
  function down(event: globalThis.PointerEvent & { currentTarget: globalThis.HTMLElement }) {
    const track = event.currentTarget
    track.setPointerCapture(event.pointerId)
    pass(drag => drag.down(event, player, volume, track), true)
  }
  const move = (event: globalThis.PointerEvent) => pass(drag => drag.move(event))
  const up = (event: globalThis.PointerEvent) => pass(drag => drag.up(event))
  const cancel = () => pass(drag => drag.cancel())
  $effect(() => {
    const [now, level] = [player, volume]
    pass(drag => drag.sync(now, level))
  })
</script>

<span class="slider" class:muted={player.muted} role="slider" tabindex="0" data-testid="volume-slider"
  aria-label="Volume {player.label}" aria-valuemin="0" aria-valuemax="100" aria-valuenow={shown}
  aria-valuetext="{shown}%" aria-disabled={!volume.enabled} aria-busy={pending}
  onpointerdown={down} onpointermove={move} onpointerup={up}
  onpointercancel={cancel} onlostpointercapture={cancel} onblur={cancel}
  onkeydown={event => pass(drag => drag.keydown(event, player, volume), true)} onkeyup={event => pass(drag => drag.keyup(event))}>
  <span class="track">{#if player.percent !== null}<span class="volume-fill" style:width="{shown}%"></span>{/if}</span>
</span>

<style>
  .slider {
    display: flex;
    align-items: center;
    min-width: 0;
    height: var(--key);
    padding-inline: calc(var(--knob) / 2);
    cursor: pointer;
    touch-action: none;
    user-select: none;
  }
  .track { flex: 1; height: calc(var(--knob) / 3); border-radius: 8px; background: var(--line); pointer-events: none; }
  .volume-fill { position: relative; display: block; height: 100%; border-radius: inherit; background: var(--primary); }
  .volume-fill::after {
    content: '';
    position: absolute;
    top: 50%;
    right: calc(var(--knob) / -2);
    width: var(--knob);
    height: var(--knob);
    margin-top: calc(var(--knob) / -2);
    border-radius: 50%;
    background: inherit;
  }
  .slider:active .volume-fill::after { box-shadow: 0 0 0 6px color-mix(in srgb, var(--primary) 30%, transparent); }
  [aria-busy='true'] .volume-fill::after { background: var(--surface); border: 3px solid var(--primary); }
  .muted .volume-fill { background: var(--muted); }
  [aria-disabled='true'] { opacity: .4; cursor: default; }
  .slider:focus-visible { outline: 3px solid var(--primary); outline-offset: -4px; border-radius: var(--control); }
</style>
