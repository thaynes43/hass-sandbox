<script lang="ts">
  import Facts from './Facts.svelte'
  import ModuleSlot from '../shell/ModuleSlot.svelte'
  import { toWireMetrics } from '../core/telemetry.ts'
  import { themeLabel } from '../core/theme.ts'
  import FaultDrill from './FaultDrill.svelte'
  import {
    faultDrill,
    lastReport,
    moduleFaults,
    resetLayout,
    session,
    slotOrder,
    theme,
    themeKept,
    version,
    view,
  } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  // The drill is only shown here. Load both on the first visit to Diagnostics.
  const loadDrill = () => Promise.resolve({ default: FaultDrill })
  const live = session.state
  const versionState = version.state

  // Full screen starts only from a tap on the button below, never on its own.
  // The viewport is measured here in CSS px and is never stored or sent.
  const supported =
    document.fullscreenEnabled === true &&
    typeof document.documentElement.requestFullscreen === 'function' &&
    typeof document.exitFullscreen === 'function'
  let viewport = $state('')
  let full = $state(false)
  let blocked = $state(false)
  const measure = () => {
    viewport = `${window.innerWidth} × ${window.innerHeight}`
    full = Boolean(document.fullscreenElement)
  }
  measure()
  const toggleFull = async () => {
    blocked = false
    try {
      await (full ? document.exitFullscreen() : document.documentElement.requestFullscreen())
    } catch {
      blocked = true
    }
  }

  // Sanitized state only: no addresses, entity IDs or identifiers are shown or kept.
  const rows = $derived([
    ['Viewport, CSS px', viewport],
    ['Full screen', supported ? (blocked ? 'Blocked by this browser' : full ? 'On' : 'Off') : 'Not available'],
    ['Data source', 'Gateway, same origin'],
    ['Connection', $live.phase],
    ['Signed in', $live.denied ? 'No' : 'Yes'],
    ['Upstream available', $live.available ? 'Yes' : 'No'],
    ['Stale', $live.stale ? 'Yes' : 'No'],
    ['Commands', 'None. This build only reads.'],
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
    ['Last telemetry report', JSON.stringify($lastReport)],
    ['Sent to gateway', JSON.stringify(toWireMetrics($lastReport) ?? {})],
  ])
</script>

<svelte:window onresize={measure} />
<svelte:document onfullscreenchange={measure} />

<section class="grid scroll" data-view={slotId} data-testid="panel-diagnostics" aria-label="Diagnostics">
  <div class="card stack" style:grid-column="span 8">
    <h1>Diagnostics</h1>
    <Facts rows={rows} />
  </div>
  <div class="stack" style:grid-column="span 4">
    <button
      type="button"
      class="chip"
      data-testid="fullscreen-toggle"
      disabled={!supported}
      onclick={toggleFull}
    >
      {full ? 'Exit full screen' : 'Full screen'}
    </button>
    <ModuleSlot slotId="diagnostics.fault-drill" label="Fault drill" load={loadDrill} />
    <button type="button" class="chip" data-testid="seed-fault" onclick={() => faultDrill.set(!$faultDrill)}>
      {$faultDrill ? 'Clear seeded fault' : 'Seed a module fault'}
    </button>
    <button type="button" class="chip" data-testid="reset-layout" onclick={resetLayout}>Reset layout</button>
  </div>
</section>
