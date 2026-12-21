// Test-only replacement for shell/runtime.ts. The pilot bundle aliases that
// module here; production never imports this file or its control session.
import { bindRoom, type DeviceControls } from '../../src/core/device-controls.ts'
import { isModel, parseServerMessage, type Model } from '../../src/core/protocol.ts'
import { hrefFor, resolveRoute, type Route } from '../../src/core/router.ts'
import { PanelSession, type SessionState } from '../../src/core/session.ts'
import { writable } from '../../src/core/store.ts'
import { applyTheme, DEFAULT_THEME, type ThemeChoice } from '../../src/core/theme.ts'
import { EMPTY_VIEW, readView, type EntryCache, type ViewData } from '../../src/core/view-model.ts'
import { MockNet, read } from '../helpers.ts'

const PILOT_VIEW = 'rooms/kitchen-dining'
const ACTION = /^(item_[0-9a-f]{24})\.(set|level)$/
if (!window.location.hash) window.history.replaceState(null, '', hrefFor(PILOT_VIEW))

// Use the same core stores and projection as the actual shell. Only transport,
// display storage and background services are replaced by the isolated harness.
export const DISPLAY_ID = 'pilot-display'
export const storage = () => null
export const route = writable<Route>(resolveRoute(window.location.hash))
export const detail = writable<{ title: string; group?: string; key?: string; keys?: readonly string[] } | null>(null)
export const view = writable<ViewData>(EMPTY_VIEW)
export const editingRoom = writable(false)
export const theme = writable<ThemeChoice>({ ...DEFAULT_THEME })
export const themeOpen = writable(false)
export const now = writable(Date.now())
export const moduleFaults = writable(0)
export const noteFault = () => moduleFaults.set(moduleFaults.get() + 1)
applyTheme(document.documentElement, theme.get())

const net = new MockNet()
let request = 0
export const session = new PanelSession({
  connect: net.connect,
  initialViewId: route.get().viewId ?? 'home',
  newRequestId: () => 'pilot-' + ++request,
})

let active = route.get().viewId ?? 'home'
let acceptedEpoch: number | null = null
let grants: readonly string[] = []
const cache: EntryCache = new WeakMap()
let seenModel: unknown = null
let seenViewId: string | null = null
let binding = makeBinding()
export const controls = writable<DeviceControls | undefined>(undefined)

function makeBinding() {
  return bindRoom(active, (id, args) => {
    const state = read(session.state)
    if (active !== PILOT_VIEW || acceptedEpoch !== state.epoch || !grants.includes(id)) return null
    const key = id.slice(0, id.lastIndexOf('.'))
    if (!view.get().entries.some(entry => entry.key === key && entry.kind === 'light' && entry.group === 'lights')) return null
    return session.command(id, args)
  })
}

function clearAuthority(): void {
  acceptedEpoch = null
  grants = []
  binding.clear()
}

function project(state = read(session.state)): void {
  if (state.model !== seenModel || state.viewId !== seenViewId) {
    seenModel = state.model
    seenViewId = state.viewId
    view.set(readView(state.viewId, state.model, cache))
  }
  if (state.denied) {
    editingRoom.set(false)
    detail.set(null)
  }
  // An outage, resync or new epoch revokes the old snapshot's capabilities.
  // A heartbeat alone can never restore them.
  if (!state.controlsEnabled || state.epoch !== acceptedEpoch || state.requestedViewId !== PILOT_VIEW) clearAuthority()
  const lights = new Set(view.get().entries.filter(entry => entry.kind === 'light' && entry.group === 'lights').map(entry => entry.key))
  const currentGrants = active === PILOT_VIEW ? grants.filter(id => lights.has(id.slice(0, id.lastIndexOf('.')))) : []
  controls.set(binding.update(state, view.get().entries, currentGrants))
  now.set(Date.now())
}
session.state.subscribe(project)

function snapshotGrants(raw: Record<string, unknown>): readonly string[] {
  if (active !== PILOT_VIEW || raw.viewId !== PILOT_VIEW || !Array.isArray(raw.grants)) return []
  const lights = new Set(view.get().entries.filter(entry => entry.kind === 'light' && entry.group === 'lights').map(entry => entry.key))
  // A malformed list grants nothing. An arbitrary item, a fan, or a service ID
  // cannot acquire permission just because its name has an allowed suffix.
  if (!raw.grants.every(id => typeof id === 'string' && ACTION.test(id) && lights.has(id.slice(0, id.lastIndexOf('.'))))) return []
  const ids = raw.grants as string[]
  if (new Set(ids).size !== ids.length || new Set(ids.map(id => id.split('.')[0])).size > 1) return []
  return ids
}

export function receive(frames: unknown[]): void {
  for (const frame of frames) {
    let text: string
    try { text = typeof frame === 'string' ? frame : JSON.stringify(frame) } catch { continue }
    if (typeof text !== 'string') continue
    let raw: unknown
    try { raw = JSON.parse(text) } catch { raw = null }
    const parsed = parseServerMessage(text)
    const before = read(session.state)
    // Invalidate captured gestures before a snapshot can synchronously publish.
    // Even an invalid or replayed snapshot cannot install fresh capabilities.
    if (isModel(raw) && raw.type === 'snapshot') {
      clearAuthority()
      project(before)
    }
    net.last.push(text)
    const after = read(session.state)
    // The real session owns request ordering, view and epoch acceptance. A
    // replaced model proves it accepted this exact snapshot, rather than a
    // rejected frame merely echoing the epoch already on screen.
    if (parsed?.type === 'snapshot' && isModel(raw) && after.model !== before.model &&
        after.viewId === parsed.viewId && after.epoch === parsed.epoch && after.seq === 0 &&
        after.requestedViewId === parsed.viewId && after.controlsEnabled) {
      acceptedEpoch = after.epoch
      grants = snapshotGrants(raw)
      project(after)
    }
  }
}

function navigate(next: Route): void {
  if (next.id === route.get().id) return
  clearAuthority()
  detail.set(null)
  editingRoom.set(false)
  active = next.viewId ?? 'home'
  binding = makeBinding()
  route.set(next)
  session.setView(active)
  project()
}

export function visit(viewId: string): void {
  const next = resolveRoute(hrefFor(viewId))
  // The synchronous route transition disposes the old binding before a caller
  // can release a held gesture. Native Back links use the same hash handler.
  window.history.replaceState(null, '', hrefFor(next.id))
  navigate(next)
}
window.addEventListener('hashchange', () => navigate(resolveRoute(window.location.hash)))

function cleanModel(model: Model | null, viewId: string | null): Model | null {
  if (model === null) return null
  return Object.fromEntries(readView(viewId, model).entries.map(({ key, ...entry }) => [key, entry]))
}

/** Only parsed view entries and the public session fields cross the driver. */
export function state(): SessionState {
  const current = read(session.state)
  return structuredClone({
    phase: current.phase, requestedViewId: current.requestedViewId, viewId: current.viewId,
    epoch: current.epoch, seq: current.seq, available: current.available, stale: current.stale,
    denied: current.denied, controlsEnabled: current.controlsEnabled,
    model: cleanModel(current.model, current.viewId), display: cleanModel(current.display, current.viewId),
    pendingActions: [...current.pendingActions], feedback: current.feedback, stats: current.stats,
  })
}

export const drain = () => net.last.sent.splice(0)

export function start(): void {
  session.start()
  net.last.open()
}
