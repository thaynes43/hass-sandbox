<script lang="ts">
  import type { Level } from '../core/device-controls.ts'
  import type { Lost } from './room-gestures.ts'

  // One reading a finger can move, or the same picture without a control. While a finger is on
  // it, new readings of the device wait: a shade moves and a light fades under the finger, and
  // the person still gets the value they let go of. Only the release sends, and only once.
  // A slide that can no longer be sent ends at once, and whoever shows this slider says so.
  interface Props {
    level?: Level
    /** The device. Another one ends the slide. */
    of: string
    /** The reading to show, or null when there is none. */
    shown: number | null
    name: string
    text: string
    /** fill: from the low end. shade: cloth from the top. mark: a handle on a track of its own. */
    look?: 'fill' | 'shade' | 'mark'
    min?: number
    max?: number
    upright?: boolean
    testid?: string
    /** The value under the finger, then null at the end. `lost` is set when nothing was sent:
        `blocked` when the device can no longer be set, `broken` when only the slide was cut off. */
    ondraft?: (value: number | null, lost?: Lost) => void
  }
  // Named one by one, with no default values and no bindable: each of those would bring Svelte's
  // proxy code into Home.
  const { level, of, shown, name, text, upright, testid, ondraft, look: style, min: least, max: most }: Props = $props()
  const look = $derived(style ?? 'fill')
  const min = $derived(least ?? 1)
  const max = $derived(most ?? 100)

  let draft = $state.raw<number | null>(null)
  function preview(value: number | null, lost?: Lost) {
    draft = value
    ondraft?.(value, lost)
  }
  let edit = $state.raw<{ of: string; pointer: number | null } | null>(null)
  let first = 0, sideways = false
  const steps = $derived(level?.steps)
  const ready = $derived(!!level?.enabled && !level.pending)
  const value = $derived(draft ?? shown)
  const low = $derived(look === 'mark' ? min : 0)
  /** Where the control itself stands. It moves by itself under any finger, also under one that does not count. */
  const spot = $derived(steps ? steps.indexOf(value ?? 0) + 1 : Math.max(min, value ?? (min + max) / 2))
  const at = $derived(value === null ? 0 : steps ? (steps.indexOf(value) + 1) / steps.length : (value - low) / (max - low))

  function drop(lost?: Lost) {
    edit = null
    if (draft !== null) preview(null, lost)
  }
  const cut = () => drop(ready ? 'broken' : 'blocked')
  // The viewer build has no controls, so nothing there can start a draft.
  if (import.meta.env.VITE_PANEL_CONTROLS === '1') {
    $effect(() => { if (edit && (!ready || edit.of !== of)) cut() })
    // A closed sheet leaves nothing behind. Its device may have gone first, so this asks nothing about it.
    $effect(() => () => drop('blocked'))
  }

  function read(input: globalThis.HTMLInputElement) {
    const next = Math.round(Number(input.value))
    preview(steps ? steps[next - 1] ?? steps[0] : Math.max(min, Math.min(max, next)))
  }
  function start(input: globalThis.HTMLInputElement, pointer: number | null) {
    if (!ready || !level) return
    edit = { of, pointer }
    read(input)
  }
  function commit(pointer: number | null) {
    // Whoever shows it may take the control away with the end of the slide.
    const next = draft, send = level?.invoke
    if (edit?.pointer !== pointer || edit.of !== of || !ready || next === null) return cut()
    drop()
    // By the device's own rule at this moment: a value it already has is no change.
    send?.(next)
  }

  const KEYS = /^(Arrow(Up|Down|Left|Right)|Home|End|Page(Up|Down))$/
  type On<E> = E & { currentTarget: globalThis.HTMLInputElement }
  function down(event: On<globalThis.PointerEvent>) {
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    if (edit) return cut() // a press without a release before it: never send what was half done
    start(event.currentTarget, event.pointerId)
    if (edit) event.currentTarget.setPointerCapture(event.pointerId)
    first = event.clientX
    sideways = false
  }
  // A swipe up or down on a bar that lies flat scrolls the sheet, and the browser takes the finger away with it.
  // That was no slide, so nothing is said. Only one that had gone along the bar was cut off.
  const taken = () => { if (upright || sideways) cut(); else drop() }
  function up(event: On<globalThis.PointerEvent>) {
    if (!event.isTrusted || edit?.pointer !== event.pointerId) return
    read(event.currentTarget)
    commit(event.pointerId)
  }
  function key(event: On<globalThis.KeyboardEvent>) {
    if (!event.isTrusted || event.repeat) return
    if (event.key === 'Escape') drop()
    else if (KEYS.test(event.key) && !edit) start(event.currentTarget, null)
  }
  function keyUp(event: On<globalThis.KeyboardEvent>) {
    if (!event.isTrusted || !KEYS.test(event.key) || !edit) return
    read(event.currentTarget)
    commit(null)
  }
</script>

<div class="slide {look}" class:upright class:none={value === null} class:still={level && !ready} style:--at={at} style:--steps={steps?.length}>
  <i aria-hidden="true"></i>
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && level}
    <input type="range" data-testid={testid} aria-label={name} aria-valuetext={text} disabled={!ready} step="1"
      min={steps ? 1 : min} max={steps ? steps.length : max} value={spot}
      onpointerdown={down} oninput={({ currentTarget }) => { if (edit) read(currentTarget); else currentTarget.value = '' + spot }} onpointerup={up}
      onpointermove={event => { sideways ||= Math.abs(event.clientX - first) > 24 }} onpointercancel={taken} onlostpointercapture={cut}
      onkeydown={key} onkeyup={keyUp} onblur={cut} />
  {/if}
</div>

<style>
  /* The one lying down, which a sheet has too. What only a room draws, upright, is in room.css. */
  .slide { position: relative; flex: 1 0 auto; height: 64px; overflow: hidden; border-radius: 18px; background: var(--track, var(--high)); }
  i { position: absolute; inset: 0 auto 0 0; width: calc(var(--at) * 100%); background: var(--fill, var(--primary)); }
  .mark > i { inset: 6px auto 6px calc(8px + var(--at) * (100% - 16px)); width: 10px; margin-left: -5px; border-radius: 5px; background: #fff; box-shadow: 0 0 0 3px #0006; }
  /* The bright edge is where the finger goes. A reading without a control has none. On the theme's own color
     it is that color's ink; a lamp's or a window's track gives its own (DeviceDetail). */
  .slide:where(:not(.mark):has(input)) > i::after {
    content: ''; position: absolute; background: var(--grip, color-mix(in srgb, var(--on-primary) 85%, transparent)); border-radius: 3px;
    inset: 25% 7px 25% auto; width: 5px;
  }
  .none > i { display: none; }
  .still { opacity: .65; }
  input { position: absolute; z-index: 2; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; touch-action: pan-y; }
  .upright > input { touch-action: none; }
  .slide:has(:focus-visible) { outline: 3px solid var(--primary); outline-offset: 3px; }
  @media (max-height: 780px) { .slide { height: 56px; } }
</style>
