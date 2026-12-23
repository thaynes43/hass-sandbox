// Test-only replacement for shell/runtime.ts. The pilot bundle aliases that
// module here; production never imports this file or its control session.
import { bindRoom, type DeviceControls } from '../../src/core/device-controls.ts'
import type { Model } from '../../src/core/protocol.ts'
import { hrefFor, resolveRoute, type Route } from '../../src/core/router.ts'
import { PanelSession } from '../../src/core/commands.ts'
import type { SessionState } from '../../src/core/session.ts'
import { writable } from '../../src/core/store.ts'
import { applyTheme, DEFAULT_THEME, type ThemeChoice } from '../../src/core/theme.ts'
import { EMPTY_VIEW, readView, type EntryCache, type ViewData } from '../../src/core/view-model.ts'
import { MockNet, read } from '../helpers.ts'

const PILOT_VIEW = 'rooms/kitchen-dining'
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
const cache: EntryCache = new WeakMap()
let seenModel: unknown = null
let seenViewId: string | null = null
let binding = makeBinding()
export const controls = writable<DeviceControls | undefined>(undefined)

function makeBinding() {
  return bindRoom(active, (id, args) => {
    const state = read(session.state)
    if (active !== PILOT_VIEW || state.viewId !== active || state.requestedViewId !== active ||
        !state.controlsEnabled || !state.grants?.includes(id)) return null
    const key = id.slice(0, id.lastIndexOf('.'))
    if (!view.get().entries.some(entry => entry.key === key && entry.kind === 'light' && entry.group === 'lights')) return null
    return session.command(id, args)
  })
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
  // Only consume grants accepted by PanelSession for this view. There is no
  // second raw-frame parser or test-only source of control permissions.
  const granted = active === PILOT_VIEW ? state.grants ?? [] : []
  controls.set(binding.update(state, view.get().entries, granted))
  now.set(Date.now())
}
session.state.subscribe(project)

export function receive(frames: unknown[]): void {
  for (const frame of frames) net.last.push(frame)
}

function navigate(next: Route): void {
  if (next.id === route.get().id) return
  binding.clear()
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
    denied: current.denied, controlsEnabled: current.controlsEnabled, grants: current.grants,
    model: cleanModel(current.model, current.viewId), display: cleanModel(current.display, current.viewId),
    pendingActions: [...current.pendingActions], feedback: current.feedback, stats: current.stats,
  })
}

export const drain = () => net.last.sent.splice(0)

export function start(): void {
  session.start()
  net.last.open()
}
