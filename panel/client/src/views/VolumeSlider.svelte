<script lang="ts">
  import { homeEpoch } from '../core/card-epoch.ts'
  import type { Player, Sheet } from '../core/music-sheet.ts'
  import { volumeTouch } from './volume-touch.ts'

  // The level follows the finger, then stays at the level asked for, marked as unconfirmed,
  // until the speaker reports one. It never claims a change by itself.
  let { player, view, send, preview, wake }: {
    player: Player
    view: Sheet
    /** `since` is when the finger gave the level. A level that has become too old is not sent. */
    send: (percent: number, since: number) => void
    preview: (text: string) => void
    wake?: () => void
  } = $props()
  type Pointer = globalThis.PointerEvent & { currentTarget: globalThis.HTMLElement }
  let draft = $state.raw<number | null>(null)
  const draw = (percent: number | null) => { draft = percent }
  const { since, lift, step, follow } = volumeTouch(async () => (await import('../core/music-volume.ts')).volumeDrag(percent => {
    draw(percent)
    preview(percent === null ? '' : `Volume ${percent}%`)
  }), () => homeEpoch(), draw, text => preview(text))
  const pending = $derived(view.pending === 'volume')
  const volume = $derived({
    value: player.percent ?? 0, enabled: player.actions.includes('volume'), pending: view.sending, invoke: (percent: number) => send(percent, since()),
  })
  const shown = $derived(draft ?? (pending ? view.wanted : undefined) ?? volume.value)

  function down(event: Pointer) {
    if (event.button || !event.isPrimary) return
    const track = event.currentTarget
    wake?.()
    track.setPointerCapture(event.pointerId)
    step(drag => drag.down(event, player, volume, track), true)
    move(event)
  }
  function move(event: Pointer) {
    if (volume.enabled && !volume.pending) follow(event)
    step(drag => drag.move(event))
  }
  function up(event: Pointer) {
    lift()
    step(drag => drag.up(event))
  }
  function keyup(event: globalThis.KeyboardEvent) {
    lift()
    step(drag => drag.keyup(event))
  }
  const cancel = () => step(drag => drag.cancel())
  $effect(() => {
    const [now, level] = [player, volume]
    step(drag => drag.sync(now, level))
  })
</script>

<span class="slider" class:muted={player.muted} role="slider" tabindex="0" data-testid="volume-slider"
  aria-label="Volume {player.label}" aria-valuemin="0" aria-valuemax="100" aria-valuenow={shown}
  aria-valuetext="{shown}%" aria-disabled={!volume.enabled} aria-busy={pending}
  onpointerdown={down} onpointermove={move} onpointerup={up}
  onpointercancel={cancel} onlostpointercapture={cancel} onblur={cancel}
  onkeydown={event => step(drag => drag.keydown(event, player, volume), !event.repeat)} onkeyup={keyup}>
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
  [aria-disabled='true'] { opacity: .4; transition: opacity 0s 1s; cursor: default; }
  .slider:focus-visible { outline: 3px solid var(--primary); outline-offset: -4px; border-radius: var(--control); }
</style>
