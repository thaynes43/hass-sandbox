<script lang="ts">
  /* global HTMLElement, PointerEvent, KeyboardEvent */
  import { cellAt, COLUMNS, paint, SWATCHES } from '../core/board-text.ts'
  import BoardFrame from './BoardFrame.svelte'

  let { frame, color, change }: { frame: string; color: string; change: (frame: string) => void } = $props()
  let area = $state.raw<HTMLElement>()
  let pointer: number | undefined
  let cursor = $state.raw(-1)
  const names = new Map<string, string>(SWATCHES)

  function draw(event: PointerEvent) {
    if (event.pointerId !== pointer || !area) return
    for (const { clientX, clientY } of event.getCoalescedEvents?.() ?? [event]) {
      const next = paint(frame, cellAt(clientX, clientY, area.getBoundingClientRect()), color)
      if (next !== frame) change(next)
    }
  }
  function start(event: PointerEvent) {
    if (event.button !== 0 || !event.isPrimary) return
    pointer = event.pointerId
    cursor = -1
    area?.setPointerCapture(pointer)
    draw(event)
  }
  function key(event: KeyboardEvent) {
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -COLUMNS, ArrowDown: COLUMNS }[event.key]
    if (step) cursor = Math.min(131, Math.max(0, cursor < 0 ? 0 : cursor + step))
    else if ((event.key === ' ' || event.key === 'Enter') && cursor >= 0) change(paint(frame, cursor, color))
    else return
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
