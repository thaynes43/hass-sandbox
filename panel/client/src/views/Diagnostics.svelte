<script lang="ts">
  import Facts from './Facts.svelte'
  import { toWireMetrics } from '../core/telemetry.ts'
  import { sanitizeMetrics } from '../core/telemetry-report.ts'
  import { themeLabel } from '../core/theme-choices.ts'
  // With this page, so that the button works even when nothing more can load.
  import { resetLayout } from '../shell/arrange.ts'
  import {
    lastReport,
    moduleFaults,
    session,
    slotOrder,
    theme,
    themeKept,
    version,
    view,
  } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const versionState = version.state

  // Sanitized state only: no addresses, entity IDs or identifiers are shown or kept.
  const rows = $derived([
    ['Data source', 'Gateway, same origin'],
    ['Connection', $live.phase],
    ['Signed in', $live.denied ? 'No' : 'Yes'],
    ['Upstream available', $live.available ? 'Yes' : 'No'],
    ['Stale', $live.stale ? 'Yes' : 'No'],
    ['Commands', import.meta.env.VITE_PANEL_CONTROLS === '1'
      ? 'Display and view grants required. None in Diagnostics.'
      : 'None. Read-only build.'],
    ['View', $live.viewId ?? 'None'],
    ['Entries shown and skipped', `${$view.entries.length} / ${$view.skipped}`],
    ['Epoch and sequence', `${$live.epoch ?? 'None'} / ${$live.seq}`],
    ['Reconnects', `${$live.stats.reconnects}`],
    ['Last reconnect', $live.stats.lastReconnectMs === null ? 'None' : `${$live.stats.lastReconnectMs} ms`],
    ['Resyncs', `${$live.stats.resyncs}`],
    ['Dropped frames', `${$live.stats.dropped}`],
    ['Module faults', `${$moduleFaults}`],
    ['Version', $versionState.current],
    ['Served version', $versionState.served ?? 'Unknown'],
    ['Update waiting for idle', $versionState.updateAvailable ? 'Yes' : 'No'],
    ['Layout order', $slotOrder.join(', ')],
    ['Theme', `${themeLabel($theme)}${$themeKept ? '' : ' (not saved in this browser)'}`],
    ['Last telemetry report', JSON.stringify(sanitizeMetrics($lastReport))],
    ['Sent to gateway', JSON.stringify(toWireMetrics($lastReport) ?? {})],
  ])
</script>

<section class="grid scroll" data-view={slotId} data-testid="panel-diagnostics" aria-label="Diagnostics">
  <div class="card stack" style="grid-column: span 8">
    <h1>Diagnostics</h1>
    <Facts rows={rows} />
  </div>
  <div class="stack" style="grid-column: span 4">
    <button type="button" class="chip" data-testid="reset-layout" onclick={resetLayout}>Reset layout</button>
  </div>
</section>

<style>
  .grid {
    display: grid;
    grid-template-columns: repeat(12, minmax(0, 1fr));
    gap: var(--gap);
    align-items: start;
  }
</style>
