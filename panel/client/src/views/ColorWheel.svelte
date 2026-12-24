<script lang="ts">
  import type { Level } from '../core/device-controls.ts'
  import { shadeOf, WHEEL } from '../core/device-details.ts'
  import type { Lost } from './room-gestures.ts'

  // The original's color wheel: the color goes around it, and from the middle outwards it gets stronger. It treats
  // a finger as Slider does: new readings wait, only the release sends, and one that can no longer be sent says so.
  const { level, of, name, ondraft }: {
    level: Level
    /** The light. Another one ends the slide. */
    of: string
    name: string
    ondraft(value: number | null, lost?: Lost): void
  } = $props()

  let draft = $state.raw<number | null>(null)
  let edit = $state.raw<{ of: string; pointer?: number }>()
  const ready = $derived(level.enabled && !level.pending)
  const value = $derived(draft ?? level.value)
  const { hue, saturation } = $derived(shadeOf(value))

  function preview(next: number | null, lost?: Lost) {
    draft = next
    ondraft(next, lost)
  }
  function drop(lost?: Lost) {
    edit = undefined
    if (draft !== null) preview(null, lost)
  }
  const cut = () => drop(ready ? 'broken' : 'blocked')
  $effect(() => { if (edit && (!ready || edit.of !== of)) cut() })
  $effect(() => () => drop('blocked'))

  /** The part of the way to the edge that is white. */
  const WHITE = .22
  type On<E> = E & { currentTarget: globalThis.HTMLElement }
  function read(event: On<globalThis.PointerEvent>) {
    const { x, y, width } = event.currentTarget.getBoundingClientRect()
    const right = event.clientX - x - width / 2, down = event.clientY - y - width / 2
    const turn = (Math.round(Math.atan2(right, -down) / Math.PI * 36) + 72) % 72
    // A finger that slides off the wheel goes on along its edge. The middle is white, and as wide as a key.
    const far = (Math.hypot(right, down) / width * 2 - WHITE) / (1 - WHITE)
    preview(turn * WHEEL + (far < 0 ? 0 : Math.max(1, Math.min(10, Math.round(far * 10))) * 10))
  }
  function commit() {
    const next = draft
    if (!ready || edit?.of !== of || next === null) return cut()
    drop()
    level.invoke(next)
  }
  function down(event: On<globalThis.PointerEvent>) {
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    if (edit) return cut() // a press without a release before it: never send what was half done
    if (!ready) return
    edit = { of, pointer: event.pointerId }
    read(event)
    event.currentTarget.setPointerCapture(event.pointerId)
  }
  function up(event: On<globalThis.PointerEvent>) {
    if (!event.isTrusted || edit?.pointer !== event.pointerId) return
    read(event)
    commit()
  }
  /** Left and right turn the color, up and down change how strong it is. */
  const KEYS: Record<string, [number, number]> = { ArrowRight: [1, 0], ArrowLeft: [71, 0], ArrowUp: [0, 10], ArrowDown: [0, -10] }
  function key(event: globalThis.KeyboardEvent) {
    if (!event.isTrusted) return
    if (event.key === 'Escape') return drop()
    const move = KEYS[event.key]
    if (!move || !ready || edit?.pointer !== undefined) return
    event.preventDefault()
    edit = { of }
    preview((hue + move[0]) % 72 * WHEEL + Math.max(0, Math.min(100, Math.round(saturation / 10) * 10 + move[1])))
  }
</script>

<div class="wheel" class:still={!ready} role="slider" tabindex="0" data-testid="device-color" aria-label={name} aria-disabled={!ready}
  aria-valuenow={hue * 5} aria-valuemin="0" aria-valuemax="355" aria-valuetext={value < 0 ? 'White' : `Hue ${hue * 5} degrees, strength ${saturation}%`}
  onpointerdown={down} onpointermove={event => { if (edit?.pointer === event.pointerId) read(event) }} onpointerup={up} onpointercancel={cut} onlostpointercapture={cut}
  onkeydown={key} onkeyup={event => { if (event.isTrusted && KEYS[event.key] && edit && edit.pointer === undefined) commit() }} onblur={cut}>
  {#if value >= 0}<i style:--far={saturation && WHITE + (1 - WHITE) * saturation / 100} style:--tint="hsl({hue * 5} 100% {100 - saturation / 2}%)" style:rotate="{hue * 5}deg"></i>{/if}
</div>

<style>
  .wheel { position: relative; width: 100%; aspect-ratio: 1; border-radius: 50%; background: radial-gradient(closest-side, #fff 22%, #fff0), conic-gradient(red, #ff0, lime, cyan, blue, #f0f, red); box-shadow: 0 0 0 1px var(--line); touch-action: none; }
  i { position: absolute; inset: 0; }
  i::after { content: ''; position: absolute; top: calc((1 - var(--far)) * 50%); left: 50%; width: 32px; height: 32px; margin: -16px; border: 4px solid var(--surface); border-radius: 50%; background: var(--tint); box-shadow: 0 0 0 2px var(--ink); }
  .still { opacity: .65; }
  .wheel:focus-visible { outline: 3px solid var(--primary); outline-offset: 3px; }
</style>
