<script lang="ts">
  import type { Level } from '../core/device-controls.ts'

  // One reading a finger can move, or the same picture without a control. A draft belongs to
  // one reading of one device: a new state, a lost grant or another command drops it. Only the
  // release sends, and only once.
  interface Props {
    level?: Level
    /** The device and its state. A change drops the draft. */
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
    /** The value under the finger, then null once it is sent or dropped. */
    ondraft?: (value: number | null) => void
  }
  // Named one by one, with no default values and no bindable: each of those would bring Svelte's
  // proxy code into Home.
  const { level, of, shown, name, text, upright, testid, ondraft, look: style, min: least, max: most }: Props = $props()
  const look = $derived(style ?? 'fill')
  const min = $derived(least ?? 1)
  const max = $derived(most ?? 100)

  let draft = $state.raw<number | null>(null)
  function preview(value: number | null) {
    draft = value
    ondraft?.(value)
  }
  let edit = $state.raw<{ of: string; source: number; pointer: number | null; invoke(value: number): void } | null>(null)
  const steps = $derived(level?.steps)
  const ready = $derived(!!level?.enabled && !level.pending)
  const value = $derived(draft ?? shown)
  const low = $derived(look === 'mark' ? min : 0)
  const at = $derived(value === null ? 0 : steps ? (steps.indexOf(value) + 1) / steps.length : (value - low) / (max - low))

  function drop() {
    edit = null
    if (draft !== null) preview(null)
  }
  // The viewer build has no controls, so nothing there can start a draft.
  if (import.meta.env.VITE_PANEL_CONTROLS === '1') {
    $effect(() => { if (edit && (!ready || edit.of !== of || edit.source !== level?.value)) drop() })
    $effect(() => drop) // a closed sheet leaves nothing behind
  }

  function read(input: globalThis.HTMLInputElement) {
    const next = Math.round(Number(input.value))
    preview(steps ? steps[next - 1] ?? steps[0] : Math.max(min, Math.min(max, next)))
  }
  function start(input: globalThis.HTMLInputElement, pointer: number | null) {
    if (!ready || !level) return
    edit = { of, source: level.value, pointer, invoke: level.invoke }
    read(input)
  }
  function commit(pointer: number | null) {
    const done = edit
    const next = draft
    drop()
    if (done?.pointer === pointer && next !== null && ready && done.of === of && done.source === level?.value && next !== done.source) done.invoke(next)
  }

  const KEYS = /^(Arrow(Up|Down|Left|Right)|Home|End|Page(Up|Down))$/
  type On<E> = E & { currentTarget: globalThis.HTMLInputElement }
  function down(event: On<globalThis.PointerEvent>) {
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    if (edit) return drop() // a press without a release before it: never send what was half done
    start(event.currentTarget, event.pointerId)
    if (edit) event.currentTarget.setPointerCapture(event.pointerId)
  }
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
      min={steps ? 1 : min} max={steps ? steps.length : max} value={steps ? steps.indexOf(value ?? 0) + 1 : Math.max(min, value ?? (min + max) / 2)}
      onpointerdown={down} oninput={event => { if (edit) read(event.currentTarget) }} onpointerup={up} onpointercancel={drop} onlostpointercapture={drop}
      onkeydown={key} onkeyup={keyUp} onblur={drop} />
  {/if}
</div>

<style>
  .slide { position: relative; flex: 1 0 auto; height: 64px; overflow: hidden; border-radius: 18px; background: var(--track, var(--high)); }
  .upright { flex: none; width: 128px; height: auto; min-height: 320px; border-radius: 30px; }
  i { position: absolute; inset: 0 auto 0 0; width: calc(var(--at) * 100%); background: var(--fill, var(--primary)); }
  .upright > i { inset: auto 0 0; width: auto; height: calc(var(--at) * 100%); }
  /* The bright edge is where the finger goes. */
  .fill > i::after, .shade > i::after {
    content: ''; position: absolute; background: #ffffffd9; border-radius: 3px;
    inset: 25% 7px 25% auto; width: 5px;
  }
  .upright.fill > i::after { inset: 9px 34% auto; width: auto; height: 5px; }
  .upright.shade > i { inset: 0 0 auto; height: calc((1 - var(--at)) * 100%); min-height: 12px; }
  .upright.shade > i::after { inset: auto 34% 3px; width: auto; height: 5px; }
  .mark > i { inset: 6px auto 6px calc(8px + var(--at) * (100% - 16px)); width: 10px; margin-left: -5px; border-radius: 5px; background: #fff; box-shadow: 0 0 0 3px #0006; }
  .none > i { display: none; }
  .still { opacity: .65; }
  .slide[style*='--steps']::before {
    content: ''; position: absolute; z-index: 1; inset: 0; pointer-events: none;
    background: repeating-linear-gradient(to top, transparent 0 calc(100% / var(--steps) - 2px), var(--canvas) 0 calc(100% / var(--steps)));
  }
  input { position: absolute; z-index: 2; inset: 0; width: 100%; height: 100%; margin: 0; opacity: 0; touch-action: none; }
  .upright > input { writing-mode: vertical-lr; direction: rtl; }
  .slide:has(:focus-visible) { outline: 3px solid var(--primary); outline-offset: 3px; }
  @media (max-height: 780px) { .slide { height: 56px; } .upright { width: 112px; height: auto; min-height: 250px; } }
</style>
