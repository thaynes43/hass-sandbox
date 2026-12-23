<script lang="ts">
  import type { PanelSession } from '../../src/core/commands.ts'
  import { heldPress } from '../held-press.ts'
  import { createPower, type Power, type PowerView } from './power.ts'

  // Test-mounted only (OP1299). The session is always injected, never imported.
  let { session, capabilities, viewId }: { session: PanelSession; capabilities: readonly string[]; viewId: string } = $props()

  let power: Power | null = null
  let seen = $state.raw<PowerView | null>(null)
  // Rows read for another view are never shown under this one.
  const rows = $derived(seen?.viewId === viewId ? seen.rows : [])

  // One list per session, grant and view. A change of any of them starts a fresh one and ends every gesture.
  $effect(() => {
    const next = createPower(session, capabilities, viewId)
    const stop = next.view.subscribe((value) => (seen = value))
    power = next
    return () => {
      stop()
      next.destroy()
      if (power === next) power = null
    }
  })
</script>

<ul class="power" data-testid="power" data-view={viewId} aria-label="Power">
  {#each rows as row (row.key)}
    <li>
      <button
        use:heldPress
        type="button"
        class="row"
        data-testid="power-{row.key}"
        data-kind={row.kind}
        data-status={row.status}
        data-on={row.on === null ? undefined : row.on ? 'true' : 'false'}
        data-reason={row.reason ?? undefined}
        aria-pressed={row.on === null ? undefined : row.on}
        aria-busy={row.status === 'pending' ? true : undefined}
        disabled={!row.canPress}
        onpointerdown={(event) => {
          if (event.isPrimary && event.button === 0) power?.hold(row.key, 'pointer')
        }}
        onpointercancel={() => power?.cancel(row.key, 'pointer')}
        onblur={() => power?.cancel(row.key, 'space')}
        onkeydown={(event) => {
          if (event.key === 'Enter' && event.repeat) event.preventDefault()
          if (event.key !== ' ') return
          event.preventDefault()
          if (!event.repeat) power?.hold(row.key, 'space')
        }}
        onkeyup={(event) => {
          if (event.key !== ' ') return
          event.preventDefault()
          power?.press(row.key, 'space')
        }}
        onclick={(event) => power?.press(row.key, event.detail ? 'pointer' : undefined)}
      >
        <span class="label ell" data-testid="power-label">{row.label}</span>
        <span class="value ell" data-testid="power-value">{row.value}</span>
        <span class="note ell" data-testid="power-note" aria-live="polite">{row.note}</span>
      </button>
    </li>
  {/each}
</ul>

<style>
  .power {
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
  .row {
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr) 160px 200px;
    align-items: center;
    gap: var(--gap);
    box-sizing: border-box;
    width: 100%;
    min-height: var(--tap);
    padding: var(--gap);
    border: 2px solid var(--line);
    border-radius: var(--control);
    background-color: var(--surface);
    color: var(--ink);
    text-align: left;
    touch-action: manipulation;
  }
  .ell {
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
  }
  .label {
    font: var(--label);
  }
  .value {
    font: var(--title);
  }
  .note {
    font: var(--detail);
    color: var(--muted);
  }
  .row[data-on='true'] {
    border-color: var(--primary);
    background-color: var(--selected);
    color: var(--on-selected);
  }
  .row[data-on='true'] .note {
    color: var(--on-selected);
  }
  .row[data-status='pending'] {
    border-color: var(--attention);
    background-color: var(--attention);
    color: var(--on-attention);
  }
  .row[data-status='pending'] .note {
    color: var(--on-attention);
  }
  .row[data-status='fault'] {
    border-color: var(--on-error);
    background-color: var(--error);
    color: var(--on-error);
  }
  .row[data-status='fault'] .note {
    color: var(--on-error);
  }
  .row[data-status='confirmed'] {
    border-color: var(--primary);
  }
  .row[data-status='disabled'],
  .row[data-status='unavailable'],
  .row[data-status='stale'] {
    border-style: dashed;
    border-color: var(--line);
    background-color: var(--high);
    color: var(--muted);
  }
  .row[data-status='disabled'] .note,
  .row[data-status='unavailable'] .note,
  .row[data-status='stale'] .note {
    color: var(--muted);
  }
</style>
