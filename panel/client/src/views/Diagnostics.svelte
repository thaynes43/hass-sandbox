<script lang="ts">
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { toWireMetrics } from '../core/telemetry.ts'
  import { featureLoader } from '../shell/registry.ts'
  import {
    faultDrill,
    lastReport,
    moduleFaults,
    resetLayout,
    session,
    slotOrder,
    transport,
    version,
  } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  const live = session.state
  const versionState = version.state

  // Sanitized state only: no addresses, entity IDs or identifiers are shown or kept.
  const rows = $derived([
    ['Data source', transport === 'ws' ? 'Gateway' : 'Fixture (in memory)'],
    ['Connection', $live.phase],
    ['Upstream available', $live.available ? 'Yes' : 'No'],
    ['Stale', $live.stale ? 'Yes' : 'No'],
    ['Controls', $live.controlsEnabled ? 'Enabled' : 'Disabled'],
    ['View', $live.viewId ?? 'None'],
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
    ['Last telemetry report', JSON.stringify($lastReport)],
    ['Sent to gateway', JSON.stringify(toWireMetrics($lastReport) ?? {})],
  ])
</script>

<section class="grid" data-view={slotId} aria-label="Diagnostics">
  <div class="card stack" style:grid-column="span 8">
    <h1>Diagnostics</h1>
    <dl class="facts">
      {#each rows as [name, value] (name)}
        <dt class="muted">{name}</dt>
        <dd>{value}</dd>
      {/each}
    </dl>
  </div>
  <div class="stack" style:grid-column="span 4">
    <ModuleSlot slotId="diagnostics.fault-drill" label="Fault drill" load={featureLoader('fixture.fault-drill')} />
    <button type="button" class="chip" data-testid="seed-fault" onclick={() => faultDrill.set(!$faultDrill)}>
      {$faultDrill ? 'Clear seeded fault' : 'Seed a module fault'}
    </button>
    <button type="button" class="chip" data-testid="reset-layout" onclick={resetLayout}>Reset layout</button>
  </div>
</section>
