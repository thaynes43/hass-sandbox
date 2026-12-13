/// <reference types="vite/client" />
import { createFixtureGateway } from '../core/fixture-gateway.ts'
import { EVERYDAY_LAYOUT, loadOrder, resetOrder, type StorageLike } from '../core/layout.ts'
import { resolveRoute, type Route } from '../core/router.ts'
import { PanelSession } from '../core/session.ts'
import { writable } from '../core/store.ts'
import { TelemetryCollector, MIN_REPORT_INTERVAL_MS, type Metrics } from '../core/telemetry.ts'
import { VersionWatcher, parseVersion, reloadAttemptsFrom, reloadTargetFrom, reloadUrl } from '../core/version.ts'
import { createWsConnect } from '../core/ws-transport.ts'

/**
 * Browser wiring for the shell. Everything with behavior worth testing lives
 * in ../core and is covered under Node; this file only connects it to the page.
 */

/** Version of this build, written by vite.config.ts. The same value goes into `version.json`. */
declare const __PANEL_VERSION__: string

/** `ws` talks to the same-origin gateway. Anything else is the in-memory fixture. */
export const transport: 'ws' | 'fixture' = import.meta.env.VITE_PANEL_TRANSPORT === 'ws' ? 'ws' : 'fixture'

// The gateway resolves the real display identity from its session. Browser
// storage is already per display, so one fixed key is enough on the client.
const DISPLAY_ID = 'this-display'

function storage(): StorageLike | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export const route = writable<Route>(resolveRoute(window.location.hash))
export const slotOrder = writable(loadOrder(storage(), DISPLAY_ID, EVERYDAY_LAYOUT))
export const moduleFaults = writable(0)
export const faultDrill = writable(false)
export const lastReport = writable<Metrics>({})

export const telemetry = new TelemetryCollector()

export const session = new PanelSession({
  connect: transport === 'ws' ? createWsConnect() : createFixtureGateway().connect,
  initialViewId: route.get().viewId ?? undefined,
  onReconnect: (ms) => telemetry.recordReconnect(ms),
})

let pendingCount = 0
session.state.subscribe((state) => (pendingCount = state.pendingActions.length))

export const version = new VersionWatcher({
  current: __PANEL_VERSION__,
  reloadedFor: reloadTargetFrom(window.location.search),
  reloadAttempts: reloadAttemptsFrom(window.location.search),
  async fetchVersion() {
    const response = await fetch(new URL('version.json', document.baseURI), { cache: 'no-store' })
    return response.ok ? parseVersion(await response.json()) : null
  },
  reload: (target, attempt) => window.location.replace(reloadUrl(window.location.href, target, attempt)),
  isBusy: () => pendingCount > 0,
})

export function noteFault(): void {
  moduleFaults.set(moduleFaults.get() + 1)
}

export function resetLayout(): void {
  slotOrder.set(resetOrder(storage(), DISPLAY_ID, EVERYDAY_LAYOUT))
}

// Event Timing's threshold is missing from the DOM typings in use.
type ObserverInit = PerformanceObserverInit & { durationThreshold?: number }

function observe(type: string, record: (entry: PerformanceEntry) => void, init: ObserverInit = {}): void {
  try {
    new PerformanceObserver((list) => list.getEntries().forEach(record)).observe({ type, buffered: true, ...init })
  } catch {
    // The entry type is not supported by this engine.
  }
}

function report(): void {
  const memory = (performance as Performance & { memory?: { usedJSHeapSize?: unknown } }).memory
  if (typeof memory?.usedJSHeapSize === 'number') telemetry.recordHeap(memory.usedJSHeapSize)
  const metrics = telemetry.snapshot()
  // Diagnostics keeps the full aggregates. The session sends only the gateway's fields.
  if (telemetry.flush((clean) => session.sendTelemetry(clean))) lastReport.set(metrics)
  setTimeout(report, MIN_REPORT_INTERVAL_MS)
}

let started = false

export function startRuntime(): void {
  if (started) return
  started = true

  window.addEventListener('hashchange', () => {
    const next = resolveRoute(window.location.hash)
    route.set(next)
    if (next.viewId !== null) session.setView(next.viewId)
  })

  // Link return and wake retry at once. The session also retries on its own timers.
  window.addEventListener('online', () => session.wake())
  window.addEventListener('pageshow', () => session.wake())
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') session.wake()
  })

  window.addEventListener('pointerdown', () => version.noteActivity(), { capture: true, passive: true })

  // The default threshold of 104 ms would hide every tap inside the budget.
  observe(
    'event',
    (entry) => {
      if (entry.name === 'pointerup' || entry.name === 'click') telemetry.recordTap(entry.duration)
    },
    { durationThreshold: 16 },
  )
  observe('longtask', (entry) => telemetry.recordLongTask(entry.duration))

  session.start()
  version.start()
  setTimeout(report, MIN_REPORT_INTERVAL_MS)
}
