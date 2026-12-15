<script lang="ts">
  // Template feature view (OP1028). It renders one view model and nothing else: no
  // imports, no commands and no reads. The model is checked against the contract
  // before anything is drawn, and whatever falls outside it reads as an error.
  // Colors and type are the shell's role tokens; each fallback is the Noctis Dark value,
  // so the view looks the same when it is rendered without the shell's stylesheet.
  type View = { status: 'ready'; count: number } | { status: 'unavailable' | 'error'; count: null }

  let { model }: { model: unknown } = $props()

  const FAULT: View = { status: 'error', count: null }
  const CELLS = [0, 1, 2, 3, 4, 5, 6, 7, 8]
  const HINTS = { ready: 'Sample reading', unavailable: 'No reading yet', error: 'This reading cannot be shown' }

  // Exactly {status, count}: a whole count from 0 to 99 when ready, null otherwise.
  function parse(value: unknown): View {
    try {
      if (typeof value !== 'object' || value === null || Array.isArray(value)) return FAULT
      if (Object.keys(value).length !== 2 || !Object.hasOwn(value, 'status') || !Object.hasOwn(value, 'count')) return FAULT
      const { status, count } = value as { status: unknown; count: unknown }
      if (status === 'ready') {
        const whole = typeof count === 'number' && Number.isInteger(count) && count >= 0 && count <= 99
        return whole ? { status, count } : FAULT
      }
      return (status === 'unavailable' || status === 'error') && count === null ? { status, count } : FAULT
    } catch {
      return FAULT
    }
  }

  const view = $derived(parse(model))
  const lit = $derived(view.status === 'ready' ? Math.min(view.count, CELLS.length) : 0)
  const text = $derived(
    view.status === 'ready'
      ? `${view.count} ${view.count === 1 ? 'item' : 'items'}`
      : view.status === 'error'
        ? 'Error'
        : 'Unavailable',
  )
</script>

<article class="sample" data-testid="feature-sample" data-status={view.status}>
  <!-- Decorative: a tray of nine places, one lit per counted entry. The text carries the meaning. -->
  <svg class="art" viewBox="0 0 96 96" width="96" height="96" aria-hidden="true" focusable="false">
    <rect class="tray" x="2" y="2" width="92" height="92" rx="8" />
    {#if view.status === 'ready'}
      {#each CELLS as cell (cell)}
        <rect
          class="cell"
          class:lit={cell < lit}
          x={11 + (cell % 3) * 26}
          y={11 + Math.floor(cell / 3) * 26}
          width="22"
          height="22"
          rx="4"
        />
      {/each}
    {:else if view.status === 'unavailable'}
      <rect class="gap" x="11" y="11" width="74" height="74" rx="4" />
      <rect class="mark" x="32" y="44" width="32" height="8" rx="4" />
    {:else}
      <rect class="mark" x="44" y="22" width="8" height="34" rx="4" />
      <circle class="mark" cx="48" cy="70" r="5" />
    {/if}
  </svg>
  <div class="text">
    <h2>Sample</h2>
    <p class="value" data-testid="sample-value">{text}</p>
    <p class="hint">{HINTS[view.status]}</p>
  </div>
</article>

<style>
  /* Flat fills only, as in the shell: no shadow, blur, filter, translucency or motion. */
  .sample {
    display: flex;
    align-items: center;
    gap: var(--gap, 16px);
    min-width: 0;
    padding: 20px;
    border-radius: var(--card, 12px);
    background: var(--surface, #2b374e);
    color: var(--ink, #ffffff);
  }

  .art {
    flex: none;
  }

  .tray {
    fill: var(--high, #35445f);
  }

  .cell {
    fill: var(--surface, #2b374e);
  }

  .cell.lit {
    fill: var(--primary, #74b9ff);
  }

  .gap {
    fill: none;
    stroke: var(--line, #4a5b7c);
    stroke-width: 2;
    stroke-dasharray: 6 6;
  }

  .mark {
    fill: var(--muted, #bac0c6);
  }

  [data-status='error'] .tray {
    fill: var(--error, #7a2d35);
  }

  [data-status='error'] .mark {
    fill: var(--on-error, #ffdcdb);
  }

  .text {
    min-width: 0;
  }

  h2,
  p {
    margin: 0;
    letter-spacing: 0;
  }

  h2 {
    font: var(--label, 600 20px/24px Roboto, Arial, system-ui, sans-serif);
    color: var(--muted, #bac0c6);
  }

  .value {
    font: var(--value, 600 34px/40px Roboto, Arial, system-ui, sans-serif);
  }

  .hint {
    font: var(--detail, 400 18px/22px Roboto, Arial, system-ui, sans-serif);
    color: var(--muted, #bac0c6);
  }
</style>
