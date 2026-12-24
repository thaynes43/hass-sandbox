/// <reference types="vite/client" />
import { GLANCE_MS, HOLD_MS, populatedShelves } from '../core/movie-view.ts'
import { EVERYDAY_LAYOUT, loadOrder, type StorageLike } from '../core/layout.ts'
import { ending } from '../core/opening.ts'
import { hrefFor, resolveRoute, type Route } from '../core/router.ts'
import { HomePanelSession, ReadOnlyPanelSession, type ReadOnlySessionState, type SessionState } from '../core/session.ts'
import { bannerText } from '../core/status.ts'
import { writable } from '../core/store.ts'
import { TelemetryCollector, MIN_REPORT_INTERVAL_MS, type Metrics } from '../core/telemetry.ts'
import { applyTheme, loadTheme, type ThemeChoice } from '../core/theme.ts'
import { VersionWatcher, draftHold, fileMissing, heldFor, parseVersion, reloadAttemptsFrom, reloadTargetFrom, reloadUrl } from '../core/version.ts'
import { EMPTY_VIEW, isCountingDown, readView, type EntryCache, type ViewData } from '../core/view-model.ts'
import { createWsConnect } from '../core/ws-transport.ts'

/**
 * Browser wiring for the shell. Everything with behavior worth testing lives
 * in ../core and is covered under Node; this file only connects it to the page.
 * The only data source is the same-origin gateway. There is no other.
 */

/** Version of this build, written by vite.config.ts. The same value goes into `version.json`. */
declare const __PANEL_VERSION__: string

// The gateway resolves the real display identity from its session. Browser
// storage is already per display, so one fixed key is enough on the client.
export const DISPLAY_ID = 'this-display'
export const foreground = writable(!document.hidden)

export function storage(): StorageLike | null {
  try {
    return window.localStorage
  } catch {
    return null
  }
}

export const route = writable<Route>(resolveRoute(window.location.hash))
export const editingRoom = writable(false)
export const slotOrder = writable(loadOrder(storage(), DISPLAY_ID, EVERYDAY_LAYOUT))
export const moduleFaults = writable(0)

// The color theme. It is applied before the first view mounts and again on every
// choice, so a change shows at once. It is kept per browser, apart from the layout.
export const theme = writable<ThemeChoice>(loadTheme(storage()))
/** Whether the picker is shown in place of the current view. The view stays mounted underneath. */
export const themeOpen = writable(false)
/** False once a choice could not be stored: it then lasts until the page is loaded again. */
export const themeKept = writable(true)
applyTheme(document.documentElement, theme.get())

export function openTheme(): void {
  themeOpen.set(true)
}

export function closeTheme(): void {
  if (themeOpen.get()) themeOpen.set(false)
}
export const lastReport = writable<Metrics>({})

export const telemetry = new TelemetryCollector()

// A server grant cannot add a command sender to the read-only build.
const Session = import.meta.env.VITE_PANEL_CONTROLS === '1' ? HomePanelSession : ReadOnlyPanelSession
export const session = new Session({
  connect: createWsConnect(),
  build: __PANEL_VERSION__,
  initialViewId: route.get().viewId ?? undefined,
  onReconnect: (ms) => telemetry.recordReconnect(ms),
})

/** The entries of the last authoritative model, read once per model change. */
export const view = writable<ViewData>(EMPTY_VIEW)
/** The real Home readings behind a room, held only within a healthy admitted connection. */
export const homeView = writable<ViewData>(EMPTY_VIEW)
/**
 * True while Home's last readings stand in for the ones a healthy link is about to send: behind a room,
 * and until the answer after it. They are as old as the visit: the gateway sends a hidden view nothing.
 * They keep their place on screen, but nothing on them acts or rings, and no lock or door reads as current.
 */
export const homeHeld = writable(false)
/** Whether Home's own last answer granted this display its controls. They stay in place while Home is held. */
export const homeActs = writable(false)
/** Why the readings on screen may be old, in the words of the header, or null while they are current. */
export const notice = writable<string | null>(null)
/**
 * The same, once it has lasted for three seconds: every color of a state then steps back. A new session or a short
 * break is over sooner, and must not make the display blink. A door or a lock does not wait for this: see `gone`.
 */
export const lapsed = writable(false)
let lapse: ReturnType<typeof setTimeout> | undefined
/** The view as the gateway sent it. Home warns in its header and keeps its cards as they are. */
let sent = EMPTY_VIEW
let retainedHome = EMPTY_VIEW
let latestSession: ReadOnlySessionState | SessionState
/**
 * The sheet that a page could not load and that the next page opens, with its first readings. It is kept for
 * that one reload only, and without a chosen title or a right to act: the new session decides on that.
 */
const SHEET_KEY = 'panel.sheet'
let sheet = takeSheet()
function takeSheet(): DetailTarget | null {
  try {
    const kept = window.sessionStorage.getItem(SHEET_KEY)
    window.sessionStorage.removeItem(SHEET_KEY)
    return kept ? JSON.parse(kept) as DetailTarget : null
  } catch {
    return null
  }
}
/** Whether a sheet or a room stands there with its content, and not only with the words that it could not load. */
const showsSheet = () => !!document.querySelector('[data-sheet]:not(:has(.lost))')
function keepSheet(): void {
  // The next version can come before the link is back. The sheet of the last page then still waits for that.
  const open = detail.get(), target = open ?? sheet
  if (!target || (open && showsSheet())) return
  const { title, group, key, keys } = target
  try {
    window.sessionStorage.setItem(SHEET_KEY, JSON.stringify({ title, group, key, keys }))
  } catch {
    // The new page then shows the view alone.
  }
}
// Grants retain their identity across ordinary diffs and heartbeats.
const grants = (state: ReadOnlySessionState | SessionState) => (state as SessionState).grants
function updateHomeView(): void {
  if (!latestSession) return
  const state = latestSession
  const next = sent
  const lost = route.get().kind === 'diagnostics' || state.denied || state.stale || !state.available || state.epoch === null
  const held = !lost && !(state.phase === 'live' && state.requestedViewId === 'home' && next.viewId === 'home')
  if (!held) {
    retainedHome = lost ? EMPTY_VIEW : next
    homeActs.set(!!grants(state)?.length)
  }
  homeHeld.set(held)
  // Home keeps its existing, warned outage behavior. A covered Home loses
  // retained readings on any loss of freshness and cannot revive on a room recovery.
  const shown = route.get().kind === 'home' && next.viewId === 'home' && !state.denied ? next : retainedHome
  if (shown !== homeView.get()) homeView.set(shown)
}
/** The local clock. Use the fastest visible cadence for timers, movie categories and minute readings. */
export const now = writable(Date.now())

let seenModel: unknown = null
let seenViewId: string | null = null
let everySecond = false
let rotating = false
let clockTimer: ReturnType<typeof setTimeout> | null = null
const entryCache: EntryCache = new WeakMap()

// A page turn can land just before a clock boundary. Start the pause at
// interaction time and resume on the first shared update after 30 seconds.
export function movieDeadline(): number {
  return Date.now() + HOLD_MS
}

function tick(): void {
  if (clockTimer !== null) clearTimeout(clockTimer)
  const time = Date.now()
  now.set(time)
  const step = everySecond ? 1000 : rotating ? GLANCE_MS : 60_000
  clockTimer = setTimeout(tick, step - (time % step) + 20)
}

session.state.subscribe((state) => {
  // The garage camera belongs to the opening session.
  // Drop the whole garage sheet before fresh door controls could appear
  // alongside an expired feed, even if a restarted gateway reuses the epoch.
  // Opened while the link was down, it has no feed yet and stays. So does one that could not load and shows nothing.
  if (latestSession && (state.epoch !== latestSession.epoch || state.available !== latestSession.available ||
    grants(state) !== grants(latestSession))) {
    if (detail.get()?.group === 'garage' && latestSession.epoch && showsSheet()) detail.set(null)
  }
  latestSession = state
  if (state.denied) sheet = null
  const told = bannerText(state)
  const turned = !told !== !notice.get()
  notice.set(told)
  if (turned) {
    clearTimeout(lapse)
    lapsed.set(false)
    if (told) lapse = setTimeout(() => lapsed.set(true), 3000)
  }
  if (state.model === seenModel && state.viewId === seenViewId && !turned) {
    updateHomeView()
    return
  }
  seenModel = state.model
  seenViewId = state.viewId
  const next = readView(state.viewId, state.model, entryCache)
  // The idle clock can trail a newly received heartbeat by almost a minute.
  // Sample time only when that reading changes, without adding a timer.
  const heartbeat = next.byGroup.health?.find((entry) => entry.healthHeartbeat)
  if (heartbeat && heartbeat.state !== view.get().byGroup.health?.find((entry) => entry.healthHeartbeat)?.state) {
    now.set(Date.now())
  }
  sent = next
  view.set(told ? readView(state.viewId, state.model, entryCache, true) : next)
  updateHomeView()
  // A refusal empties the model. A sheet left open then has nothing of the last identity to show.
  if (state.denied) editingRoom.set(false)
  if (state.denied && detail.get() !== null) detail.set(null)
  if (state.denied) assistant.set(null)
  if (sheet && state.phase === 'live') {
    // Whoever has opened the picker or Arrange meanwhile keeps that. So does who has gone elsewhere (dismissLayers).
    if (!detail.get() && !themeOpen.get() && !arrange.get().on) detail.set(sheet)
    sheet = null
  }
})

route.subscribe(updateHomeView)

export const version = new VersionWatcher({
  current: __PANEL_VERSION__,
  reloadedFor: reloadTargetFrom(window.location.search),
  reloadAttempts: reloadAttemptsFrom(window.location.search),
  async fetchVersion() {
    // A read that never ends would be the last one, and "Try again" would wait for it.
    const response = await fetch(new URL('version.json', document.baseURI), { cache: 'no-store', signal: AbortSignal.timeout(10_000) })
    return response.ok ? parseVersion(await response.json()) : null
  },
  reload(target, attempt) {
    keepSheet()
    const { location } = window
    const next = reloadUrl(location.href, target, attempt)
    // Going to the address that is already open only follows its hash, and loads nothing.
    if (next === location.href) location.reload()
    else location.replace(next)
  },
  // Touches inside Music Assistant never reach this page, so an open one is not idle. But a wall
  // left there must not miss every new version. The music plays on, as the server runs it.
  isBusy: () => assistantHolds() || draft.holds() || ('pendingActions' in latestSession && latestSession.pendingActions.length > 0),
  // A reload would close these. A sheet that says it could not load has nothing to lose, and opens again after it.
  isOpen: () => themeOpen.get() || arrange.get().on || showsSheet(),
})

export function noteFault(): void {
  moduleFaults.set(moduleFaults.get() + 1)
}

/** What the detail sheet shows: one group of the view on screen, or one entry of it. */
export interface DetailTarget {
  title: string
  group?: string
  /** What was tapped on the card. The calendar opens on the day of that row. */
  from?: unknown
  /** Whether the speaker card that opened the Music sheet had its controls. */
  acts?: boolean
  boardInfo?: boolean
  movie?: import('../core/movie-title.ts').MoviePick
  key?: string
  keys?: readonly string[]
}
export const detail = writable<DetailTarget | null>(null)
const draft = draftHold(detail, () => !!document.querySelector('[data-unsaved]'), 600_000)

/**
 * Music Assistant over the whole page, with the view that frames it. It is kept apart
 * from Home and its sheets: a session that drops for a moment must not end it mid-use.
 */
export const assistant = writable<{ View: typeof import('../views/MusicAssistant.svelte').default; url: string } | null>(null)
const assistantHolds = heldFor(assistant, 2 * 3_600_000)

// Diagnostics can retain the Home model. Follow the visible route and sheets too.
function updateClock(): void {
  const next = view.get()
  const sheet = route.get().kind === 'home' && !themeOpen.get() && detail.get()?.group
  // Someone can only stop a pending repair in time if its countdown is true to the second.
  const counting = next.entries.some(isCountingDown) || sheet === 'board' ||
    (sheet === 'health' && next.byGroup.health?.some(({ healthReport }) => healthReport?.repair?.due)) || false
  // The legacy health card checks for expiry every 15 seconds. Share the
  // movie boundary even on a quiet Home or while inspecting Health.
  const glance = route.get().kind === 'home' && !themeOpen.get() && (
    (next.byGroup.health && (!detail.get() || detail.get()?.group === 'health')) ||
    (!detail.get() && populatedShelves(next.byGroup.movies ?? []).length > 1)
  )
  if (counting !== everySecond || glance !== rotating) {
    everySecond = counting
    rotating = glance
    if (clockTimer !== null) tick()
  }
}

view.subscribe(updateClock)
route.subscribe(updateClock)
detail.subscribe(updateClock)
themeOpen.subscribe(updateClock)

// Arrange mode. Only the order of the movable Home groups changes, and it is
// saved on every change. Undo steps back through this visit's changes.
export interface ArrangeState {
  on: boolean
  picked: string | null
  undo: readonly (readonly string[])[]
}
const STILL: ArrangeState = { on: false, picked: null, undo: [] }
export const arrange = writable(STILL)

/**
 * How cards change places loads with the first tap on Arrange, and a tap made before that waits for it.
 * If it cannot load, Arrange ends, and the page loads again once nothing is open (version.ts).
 */
function arranging(act: (how: typeof import('./arrange.ts')) => void): void {
  void import('./arrange.ts').then(act, () => arrange.set(STILL))
}

export function toggleArrange(): void {
  detail.set(null)
  // Done works at once, also while the file is on its way. A tap that still waits for it then moves nothing.
  if (arrange.get().on) {
    ending() // Theme comes back right under the finger
    return arrange.set(STILL)
  }
  arrange.set({ ...STILL, on: true })
  arranging(() => {})
}

/** Closes whatever lies over the view: the detail sheet, the picker and Arrange. A closed layer is left alone. */
export function dismissLayers(): void {
  sheet = null
  editingRoom.set(false)
  if (detail.get() !== null) detail.set(null)
  closeTheme()
  if (arrange.get().on) arrange.set(STILL)
}

/** Leaving a room runs the hash handler once, including when a detail is open. */
export function goHome(): void {
  window.location.hash = hrefFor('home')
}

export const pickGroup = (group: string) => arranging((how) => how.pickGroup(group))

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
    dismissLayers()
    route.set(next)
    // Diagnostics starts on Home scope on a cold launch. Do the same
    // on navigation so an unseen room cannot retain its image access.
    session.setView(next.viewId ?? 'home')
  })

  // Link return, wake and a touch retry at once. The session also retries on its own timers.
  for (const type of ['online', 'pageshow', 'pointerdown']) {
    window.addEventListener(type, () => session.wake(), { capture: true, passive: true })
  }
  document.addEventListener('visibilitychange', () => {
    foreground.set(!document.hidden)
    if (document.visibilityState === 'visible') {
      session.wake()
      tick()
    }
  })

  // Typing counts as much as a touch: a reload must not take a draft away.
  for (const type of ['pointerdown', 'keydown', 'input']) {
    window.addEventListener(type, ({ target }) => {
      version.noteActivity()
      // A slider for a light or the sound acts at once and leaves nothing to lose.
      draft.touch(type === 'input' && (target as HTMLInputElement).type !== 'range')
    }, { capture: true, passive: true })
  }

  // Let the browser finish the gesture, then settle each lunch menu
  // or the room grid on a whole line. Other scrollports keep native behavior.
  document.addEventListener('scrollend', ({ target }) => {
    if (!(target instanceof Element) || target.scrollTop + target.clientHeight >= target.scrollHeight - 1) return
    const style = getComputedStyle(target)
    const step = style.getPropertyValue('--snap-step')
    const line = step === 'menu' ? parseFloat(style.lineHeight) : parseFloat(step)
    if (line) target.scrollTop = Math.round(target.scrollTop / line) * line
  }, true)

  // The default threshold of 104 ms would hide every tap inside the budget.
  observe(
    'event',
    (entry) => {
      if (entry.name === 'pointerup' || entry.name === 'click') telemetry.recordTap(entry.duration)
    },
    { durationThreshold: 16 },
  )
  observe('longtask', (entry) => telemetry.recordLongTask(entry.duration))
  // One place for every view that loads on demand, whatever it shows on a failure.
  observe('resource', (entry) => {
    if (fileMissing(entry as PerformanceResourceTiming)) version.fileFailed()
  })

  tick()
  session.start()
  version.start()
  setTimeout(report, MIN_REPORT_INTERVAL_MS)
}
