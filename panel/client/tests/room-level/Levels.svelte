<script lang="ts">
  import type { PanelSession } from '../../src/core/commands.ts'
  import { createLevels, type LevelRow, type Levels, type LevelsView, type LevelStep } from './levels.ts'

  // Test-mounted only (OP1317). The session is always injected, never imported.
  let { session, capabilities, viewId }: { session: PanelSession; capabilities: readonly string[]; viewId: string } = $props()

  const KEYS: Readonly<Record<string, LevelStep>> = { ArrowLeft: 'decrease', ArrowRight: 'increase', Home: 'min', End: 'max' }

  let levels: Levels | null = null
  let seen = $state.raw<LevelsView | null>(null)
  // Rows read for another view are never shown under this one.
  const rows = $derived(seen?.viewId === viewId ? seen.rows : [])
  // The one drag in progress: its row and the pointer that started it.
  let active: { key: string; pointer: number } | null = null

  // One list per session, grant and view. A change of any of them starts a fresh one and ends every drag.
  $effect(() => {
    const next = createLevels(session, capabilities, viewId)
    const stop = next.view.subscribe((value) => (seen = value))
    levels = next
    return () => {
      stop()
      next.destroy()
      active = null
      if (levels === next) levels = null
    }
  })

  /** The parts of a pointer event on a slider, and of a key event, that are read here. */
  type Point = {
    clientX: number
    pointerId: number
    isPrimary: boolean
    button: number
    currentTarget: { getBoundingClientRect(): { left: number; width: number }; setPointerCapture(pointer: number): void }
  }
  type Key = { key: string; repeat: boolean; altKey: boolean; ctrlKey: boolean; metaKey: boolean; preventDefault(): void }

  /** Where the pointer is across the whole slider, left edge 0 and right edge 100. Not a number on a slider of no width. */
  function at(event: Point): number {
    const rect = event.currentTarget.getBoundingClientRect()
    return Math.min(100, Math.max(0, Math.round(((event.clientX - rect.left) * 100) / rect.width)))
  }

  const mine = (row: LevelRow, event: Point) => active?.key === row.key && active.pointer === event.pointerId
  const shown = (row: LevelRow) => row.preview ?? row.percent
  const text = (row: LevelRow) => (row.preview === null ? row.value : row.preview === 0 ? 'Off' : `${row.preview}%`)

  function down(row: LevelRow, event: Point) {
    if (!event.isPrimary || event.button !== 0) return
    if (active) levels?.cancel(active.key)
    active = null
    if (!levels?.begin(row.key, at(event))) return
    active = { key: row.key, pointer: event.pointerId }
    // The drag follows the finger past the slider's edges. A pointer that cannot be captured still drags inside it.
    try {
      event.currentTarget.setPointerCapture(event.pointerId)
    } catch {
      // Not captured: the drag still works while the pointer stays on the slider.
    }
  }

  function up(row: LevelRow, event: Point) {
    if (!mine(row, event)) return
    active = null
    levels?.commit(row.key, at(event))
  }

  /** The browser took the gesture (a vertical scroll), or the pointer was lost: nothing is sent. */
  function drop(row: LevelRow, event: Point) {
    if (!mine(row, event)) return
    active = null
    levels?.cancel(row.key)
  }

  function key(row: LevelRow, event: Key) {
    const step = KEYS[event.key]
    if (!step || !Object.hasOwn(KEYS, event.key) || event.altKey || event.ctrlKey || event.metaKey || !row.canSet) return
    event.preventDefault()
    // One command for one key press: a held key does not walk the level.
    if (!event.repeat) levels?.step(row.key, step)
  }
</script>

<ul class="levels" data-testid="levels" data-view={viewId} aria-label="Levels">
  {#each rows as row (row.key)}
    <li>
      <div
        class="level"
        role="slider"
        tabindex="0"
        data-testid="level-{row.key}"
        data-kind={row.kind}
        data-status={row.status}
        data-reason={row.reason ?? undefined}
        data-preview={row.preview ?? undefined}
        data-target={row.target ?? undefined}
        aria-label={row.label}
        aria-orientation="horizontal"
        aria-valuemin="0"
        aria-valuemax="100"
        aria-valuenow={row.percent ?? undefined}
        aria-valuetext={row.note ? `${row.value}, ${row.note}` : row.value}
        aria-disabled={row.canSet ? undefined : true}
        aria-busy={row.status === 'pending' ? true : undefined}
        style:--level="{shown(row) ?? 0}%"
        style:--mark="{row.target ?? 0}%"
        onpointerdown={(event) => down(row, event)}
        onpointermove={(event) => {
          if (mine(row, event)) levels?.move(row.key, at(event))
        }}
        onpointerup={(event) => up(row, event)}
        onpointercancel={(event) => drop(row, event)}
        onlostpointercapture={(event) => drop(row, event)}
        onkeydown={(event) => key(row, event)}
      >
        {#if shown(row) !== null}<span class="fill" data-testid="level-fill" aria-hidden="true"></span>{/if}
        {#if row.target !== null}<span class="mark" data-testid="level-mark" aria-hidden="true"></span>{/if}
        <span class="label" data-testid="level-label">{row.label}</span>
        <span class="value" data-testid="level-value">{text(row)}</span>
        <span class="note" data-testid="level-note">{row.note}</span>
      </div>
    </li>
  {/each}
</ul>

<style>
  .levels {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--gap);
    box-sizing: border-box;
    margin: 0;
    padding: var(--gap);
    list-style: none;
    background-color: var(--canvas);
    color: var(--ink);
  }
  /* The whole row is the slider: its full width is the 0 to 100 scale. */
  .level {
    position: relative;
    display: grid;
    grid-template-columns: minmax(0, 1fr) auto;
    align-items: center;
    column-gap: var(--gap);
    row-gap: 4px;
    box-sizing: border-box;
    width: 100%;
    min-height: var(--tap);
    padding: var(--gap) 20px;
    overflow: hidden;
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--on-selected);
    cursor: ew-resize;
    /* A sideways drag is the slider's. An up or down one stays the page's scroll. */
    touch-action: pan-y;
    user-select: none;
    -webkit-user-select: none;
  }
  .level:focus-visible {
    outline: 3px solid var(--primary);
    outline-offset: 2px;
  }
  .fill,
  .mark {
    position: absolute;
    inset-block: 0;
    inset-inline-start: 0;
    box-sizing: border-box;
    pointer-events: none;
  }
  .fill {
    inline-size: var(--level);
    border-inline-end: 4px solid var(--primary);
    background-color: var(--selected);
  }
  /* Where a command in flight is heading. The fill stays at the level last read. */
  .mark {
    inline-size: var(--mark);
    border-inline-end: 4px dotted var(--on-attention);
  }
  .label,
  .value,
  .note {
    position: relative;
    pointer-events: none;
  }
  .label {
    grid-column: 1;
    font: var(--label);
    overflow-wrap: anywhere;
  }
  .value {
    grid-area: 1 / 2 / span 2;
    min-inline-size: 5ch;
    font: var(--value);
    font-variant-numeric: tabular-nums;
    text-align: end;
    white-space: nowrap;
  }
  /* The line is always there, so a note coming or going never moves the slider under a finger. */
  .note {
    grid-column: 1;
    justify-self: start;
    min-block-size: 22px;
    border-radius: var(--pill);
    font: var(--detail);
    overflow-wrap: anywhere;
  }
  .level[data-preview] {
    border-color: var(--primary);
  }
  .level[data-status='confirmed'] {
    border-color: var(--primary);
  }
  .level[data-status='pending'] {
    border-color: var(--on-attention);
    cursor: progress;
  }
  .level[data-status='pending'] .note {
    padding-inline: 10px;
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .level[data-status='fault'] {
    border-color: var(--on-error);
  }
  .level[data-status='fault'] .note {
    padding-inline: 10px;
    background-color: var(--error);
    color: var(--on-error);
  }
  .level[data-status='disabled'],
  .level[data-status='unavailable'],
  .level[data-status='stale'] {
    border-style: dashed;
    color: var(--ink);
    cursor: default;
  }
  .level[data-status='disabled'] .fill,
  .level[data-status='stale'] .fill {
    border-inline-end-color: var(--muted);
    background-color: var(--high);
  }
  .level[data-status='disabled'] .note,
  .level[data-status='unavailable'] .note,
  .level[data-status='stale'] .note {
    color: var(--muted);
  }
  .level[data-status='unavailable'] .value {
    font: var(--title);
    color: var(--muted);
  }
</style>
