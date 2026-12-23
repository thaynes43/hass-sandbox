<script lang="ts">
  /* global HTMLElement, PointerEvent, KeyboardEvent */
  import { cellAt, COLUMNS, paint, SWATCHES } from '../core/board-text.ts'
  import BoardFrame from './BoardFrame.svelte'

  let { frame, color, change }: { frame: string; color: string; change: (frame: string, first: boolean) => void } = $props()
  let area = $state.raw<HTMLElement>()
  let pointer: number | undefined
  let drawn = false
  let cursor = $state.raw(-1)
  const names = new Map<string, string>(SWATCHES)

  // `first` marks where a stroke begins, so one Undo takes back the whole stroke.
  function put(at: number) {
    const next = paint(frame, at, color)
    if (next === frame) return
    change(next, !drawn)
    drawn = true
  }
  function draw(event: PointerEvent) {
    if (event.pointerId !== pointer || !area) return
    const points = event.getCoalescedEvents?.()
    for (const { clientX, clientY } of points?.length ? points : [event]) {
      put(cellAt(clientX, clientY, area.getBoundingClientRect()))
    }
  }
  function start(event: PointerEvent) {
    if (event.button !== 0 || !event.isPrimary) return
    pointer = event.pointerId
    cursor = -1
    drawn = false
    area?.setPointerCapture(pointer)
    draw(event)
  }
  function key(event: KeyboardEvent) {
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -COLUMNS, ArrowDown: COLUMNS }[event.key]
    if (step) cursor = Math.min(131, Math.max(0, cursor < 0 ? 0 : cursor + step))
    else if ((event.key === ' ' || event.key === 'Enter') && cursor >= 0) {
      drawn = false
      put(cursor)
    } else return
    event.preventDefault()
  }
</script>

<!-- The frame has an even gap between tiles, so a point maps to its cell by proportion. -->
<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
<div class="draw" bind:this={area} role="application" tabindex="0" data-testid="board-draw"
  aria-label="Drawing area. Arrow keys move, Space paints."
  onpointerdown={start} onpointermove={draw} onpointerup={() => pointer = undefined} onpointercancel={() => pointer = undefined}
  onkeydown={key} onblur={() => cursor = -1}>
  <BoardFrame {frame} />
  {#if cursor >= 0}
    <span class="cursor" style:left="{cursor % COLUMNS / COLUMNS * 100}%" style:top="{Math.floor(cursor / COLUMNS) / 6 * 100}%"></span>
    <span class="told" role="status">Row {Math.floor(cursor / COLUMNS) + 1}, column {cursor % COLUMNS + 1}, {names.get(frame[cursor])?.toLowerCase() ?? (frame[cursor].trim() || 'empty')}</span>
  {/if}
</div>

<style>
  .draw { position: relative; touch-action: none; cursor: crosshair; }
  .draw :global(.vb) { pointer-events: none; }
  .cursor { position: absolute; width: calc(100% / 22); height: calc(100% / 6); outline: 3px solid var(--primary); pointer-events: none; }
  .told { position: absolute; clip-path: inset(50%); }
</style>
