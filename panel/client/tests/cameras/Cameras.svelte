<script lang="ts">
  import {
    blankGrid,
    createCameraGrid,
    type CameraGrid,
    type CameraGridView,
    type CameraLoad,
    type CameraSource,
    type CameraVisibility,
  } from './camera-grid.ts'

  // Test-mounted only (OP1195). The cameras, the loader and both callbacks are always injected.
  let {
    cameras,
    load,
    select,
    home,
    visibility,
  }: {
    cameras: readonly CameraSource[]
    load: CameraLoad
    select: (id: string | null) => void
    home: () => void
    visibility?: CameraVisibility
  } = $props()

  let grid: CameraGrid | null = null
  let seen = $state.raw<CameraGridView | null>(null)
  const view = $derived(seen ?? blankGrid(cameras))

  // One grid per set of cameras and callbacks. A change of any of them starts a fresh one, with nothing selected.
  $effect(() => {
    const next = createCameraGrid({ cameras, load, select, home, visibility })
    const stop = next.view.subscribe((value) => (seen = value))
    grid = next
    return () => {
      stop()
      next.destroy()
      if (grid === next) grid = null
      seen = null
    }
  })
</script>

<section
  class="cameras"
  data-testid="cameras"
  data-mode={view.expanded ? 'expanded' : 'grid'}
  data-selected={view.selected ?? undefined}
  data-paused={view.paused ? 'true' : undefined}
  aria-label="Cameras"
  onpointerdown={() => grid?.touch()}
>
  {#if view.expanded}
    {@const shown = view.expanded}
    <div class="expanded" data-testid="cameras-expanded" data-camera={shown.id} data-status={shown.status}>
      <div class="bar">
        <button type="button" class="back" data-testid="camera-back" onclick={() => grid?.back()}>Back</button>
        <span class="label ell" data-testid="cameras-expanded-label">{shown.label}</span>
        <span class="note ell" data-testid="cameras-expanded-status" data-status={shown.status} role="status"
          >{shown.note}</span
        >
      </div>
      <div class="frame">
        {#if shown.id !== null && shown.url !== null}
          {@const id = shown.id}
          {@const url = shown.url}
          <img class="still whole" src={url} alt={shown.label} draggable="false" onerror={() => grid?.failed(id, url)} />
        {/if}
      </div>
    </div>
  {:else}
    <div class="grid" data-testid="cameras-grid">
      {#each view.cells as cell (cell.index)}
        {#if cell.id === null}
          <div class="cell" data-testid="cameras-empty-{cell.index}" data-status="empty">
            <span class="frame"></span>
            <span class="label ell">{cell.label}</span>
          </div>
        {:else}
          {@const id = cell.id}
          <button
            type="button"
            class="cell"
            data-testid="camera-{id}"
            data-status={cell.status}
            onclick={() => grid?.open(id)}
          >
            <span class="frame">
              {#if cell.url !== null}
                {@const url = cell.url}
                <img class="still" src={url} alt="" draggable="false" onerror={() => grid?.failed(id, url)} />
              {/if}
            </span>
            <span class="label ell">{cell.label}</span>
            <span class="note ell" data-testid="cameras-status-{id}" data-status={cell.status}>{cell.note}</span>
          </button>
        {/if}
      {/each}
    </div>
  {/if}
</section>

<style>
  .cameras {
    box-sizing: border-box;
    width: 100%;
    height: 100%;
    min-height: 0;
    padding: var(--gap);
    background-color: var(--canvas);
    color: var(--ink);
  }
  /* Three by three whatever is in the cells, so a camera never moves to another place. */
  .grid {
    display: grid;
    grid-template: repeat(3, minmax(0, 1fr)) / repeat(3, minmax(0, 1fr));
    gap: var(--gap);
    width: 100%;
    height: 100%;
  }
  .cell {
    display: grid;
    grid-template: minmax(0, 1fr) var(--tap) / minmax(0, 1fr) auto;
    align-items: center;
    gap: 0 var(--gap);
    box-sizing: border-box;
    min-width: 0;
    min-height: 0;
    margin: 0;
    padding: 0;
    overflow: hidden;
    border: 2px solid var(--line);
    border-radius: var(--card);
    background-color: var(--surface);
    color: var(--ink);
    font: var(--label);
    text-align: start;
  }
  .frame {
    display: block;
    grid-column: 1 / -1;
    align-self: stretch;
    min-width: 0;
    min-height: 0;
    overflow: hidden;
    background-color: var(--high);
  }
  .still {
    display: block;
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .whole {
    object-fit: contain;
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .label {
    min-width: 0;
    padding-inline-start: var(--gap);
    font: var(--label);
  }
  .note {
    padding-inline-end: var(--gap);
    font: var(--detail);
    color: var(--muted);
  }
  .cell[data-status='empty'],
  .cell[data-status='unavailable'] {
    border-style: dashed;
    background-color: var(--high);
    color: var(--muted);
  }
  .cell[data-status='stale'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .cell[data-status='stale'] .note {
    color: var(--on-attention);
  }
  .expanded {
    display: grid;
    grid-template: var(--tap) minmax(0, 1fr) / minmax(0, 1fr);
    gap: var(--gap);
    width: 100%;
    height: 100%;
  }
  .expanded .frame {
    border: 2px solid var(--line);
    border-radius: var(--card);
  }
  .expanded[data-status='unavailable'] .frame {
    border-style: dashed;
  }
  .expanded[data-status='stale'] .frame {
    border-color: var(--attention);
  }
  .bar {
    display: grid;
    grid-template: minmax(0, 1fr) / auto minmax(0, 1fr) auto;
    align-items: center;
    gap: var(--gap);
    min-width: 0;
  }
  .bar .label {
    padding: 0;
    font: var(--title);
  }
  .bar .note {
    padding: 0;
    font: var(--label);
  }
  .back {
    box-sizing: border-box;
    min-width: calc(var(--tap) * 2);
    min-height: var(--tap);
    padding: 0 var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    font: var(--label);
  }
</style>
