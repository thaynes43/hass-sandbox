import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { cameraDemand } from '../src/core/camera-demand.ts'
import { PanelSession } from '../src/core/commands.ts'
import { GRACE_MS, HELD_MS, type SessionState } from '../src/core/session.ts'
import { bannerText } from '../src/core/status.ts'
import type { Writable } from '../src/core/store.ts'
import { MockNet, read, snapshot } from './helpers.ts'

// The way back Home from a room: what the display says, holds and gives up while it waits for the answer.
const ROOM = 'rooms/kitchen-dining'

// Load the real shell subscription without starting the browser or opening a socket.
registerHooks({
  load(url, context, next) {
    if (!url.endsWith('/shell/runtime.ts')) return next(url, context)
    const source = readFileSync(new URL(url), 'utf8')
      .replace("declare const __PANEL_VERSION__: string", "const __PANEL_VERSION__ = 'test'")
      .replace('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
    return { format: 'module-typescript', shortCircuit: true, source: `
      const document = { hidden: false, documentElement: { setAttribute() {} } }
      const window = { location: { hash: '', search: '' } }
      ${source}` }
  },
})

// The page that core/opening.ts marks.
Object.assign(globalThis, { document: { body: { classList: { toggle() {} } } } })

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'] }))
afterEach(() => mock.timers.reset())

function display() {
  const net = new MockNet()
  let next = 0
  let epoch = 0
  const session = new PanelSession({ connect: net.connect, newRequestId: () => `r${++next}`, random: () => 1 })
  const state = () => read(session.state)
  const answer = () => {
    const { requestId, viewId } = net.last.sent.findLast((frame) => frame.type === 'view' || frame.type === 'hello') as { requestId: string; viewId: string }
    net.last.push(snapshot(requestId, viewId, ++epoch))
  }
  session.start()
  net.last.open()
  answer()
  return { net, session, state, answer, notice: () => bannerText(state()) }
}

test('a change of view says nothing for a second, and an answer that is late is announced', () => {
  const { session, state, answer, notice } = display()
  session.setView(ROOM)
  assert.equal(state().phase, 'syncing')
  assert.equal(notice(), null)
  mock.timers.tick(GRACE_MS - 1)
  assert.equal(notice(), null)
  const seen: (string | null)[] = []
  const stop = session.state.subscribe((next) => seen.push(bannerText(next)))
  mock.timers.tick(1)
  assert.match(seen.at(-1) ?? '', /^Updating/)
  answer()
  assert.equal(notice(), null)

  // The way back starts its own second, also when the room itself never answered.
  session.setView('home')
  assert.equal(notice(), null)
  session.setView(ROOM)
  mock.timers.tick(GRACE_MS)
  assert.match(notice() ?? '', /^Updating/)
  session.setView('home')
  assert.equal(notice(), null)
  mock.timers.tick(GRACE_MS)
  assert.match(notice() ?? '', /^Updating/)
  stop()
  session.stop()
})

test('readings older than ten minutes are announced at once on the way back', () => {
  const { net, session, answer, notice } = display()
  let beats = 0
  const stay = (ms: number) => {
    for (let gone = 0; gone < ms; gone += 5000) {
      net.last.push({ type: 'heartbeat', id: `h${++beats}`, available: true })
      mock.timers.tick(5000)
    }
  }
  session.setView(ROOM)
  answer()
  stay(HELD_MS)
  session.setView('home')
  assert.equal(notice(), null)
  // Home did not answer, so another room in between does not make its readings any younger.
  session.setView('rooms/shed')
  answer()
  stay(5000)
  session.setView('home')
  assert.match(notice() ?? '', /^Updating/)
  answer()
  assert.equal(notice(), null)
  session.setView(ROOM)
  answer()
  session.setView('home')
  assert.equal(notice(), null)
  session.stop()
})

test('a view answered in time leaves no timer that could announce it later', () => {
  const { session, state, answer } = display()
  session.setView(ROOM)
  mock.timers.tick(200)
  answer()
  let published = 0
  const stop = session.state.subscribe(() => published++)
  mock.timers.tick(GRACE_MS)
  assert.equal(published, 1, 'only the subscription itself')
  assert.equal(state().asking, false)
  stop()
  session.stop()
})

test('offline, refused and unavailable are told at once, and never get the second again', () => {
  for (const [end, text] of [
    [({ net }) => net.last.drop(), /^Reconnecting/],
    [({ net }) => net.last.handlers.onClose(4401), /signed out/],
    [({ net }) => net.last.push({ type: 'heartbeat', id: 'h1', available: false }), /not answering/],
  ] as [(d: ReturnType<typeof display>) => void, RegExp][]) {
    const d = display()
    d.session.setView(ROOM)
    end(d)
    assert.match(d.notice() ?? '', text)
    d.session.setView('home')
    assert.match(d.notice() ?? '', text)
    d.session.stop()
  }
  // Home Assistant is back, but nothing it says has arrived. Old values stay announced.
  const d = display()
  d.net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  d.net.last.push({ type: 'heartbeat', id: 'h2', available: true })
  assert.match(d.notice() ?? '', /^Updating/)
  d.session.setView(ROOM)
  assert.match(d.notice() ?? '', /^Updating/)
  d.session.stop()
})

test('a camera is never asked for under an epoch that is on its way out', () => {
  const { session, state, answer } = display()
  const cameras = [{ key: 'cam_1', label: 'Drive', group: 'cameras', kind: 'camera', state: 'idle', attributes: {} }]
  const epoch = state().epoch
  assert.equal(cameraDemand(cameras, state(), epoch, true), 'cam_1')
  session.setView(ROOM)
  session.setView('home')
  assert.equal(cameraDemand(cameras, state(), epoch, true), '')
  answer()
  assert.equal(cameraDemand(cameras, state(), epoch, true), '')
  session.stop()
})

test('a held health card keeps the ages it was left with', () => {
  const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
  assert.match(card, /healthTime = \$derived\.by\(\(\) => \{\s+if \(!\$homeHeld\) sent = \$now\s+return sent/)
  // The space after the name is in its words: Svelte drops one at the start of an element.
  assert.ok(card.includes('healthReadings(source, healthTime,') && card.includes("{cue ? '' : 'AppDaemon '}<span>· {beat?.healthHeartbeat ? describe(beat, healthTime)"))
  const home = readFileSync(new URL('../src/views/Home.svelte', import.meta.url), 'utf8')
  assert.ok(home.includes('.held .beat > span { visibility: hidden; }'), 'no age is told from an old reading')
  assert.ok(card.includes('<HealthGlance {entries} now={healthTime} fitted={(text) => (cue = text)} />'))
})

test('Home and its controls are held through a room visit, and given up with the grant or the link', async () => {
  const { homeActs, homeHeld, homeView, session } = await import('../src/shell/runtime.ts')
  const store = session.state as Writable<SessionState>
  const now = () => [homeHeld.get(), homeActs.get(), homeView.get().viewId]
  const home: SessionState = {
    ...store.get(), phase: 'live', available: true, stale: false, denied: false, requestedViewId: 'home', viewId: 'home', model: {}, epoch: 1, grants: ['item.play'],
  }
  const asked = { ...home, phase: 'syncing' as const, requestedViewId: ROOM, grants: undefined }
  const room = { ...asked, phase: 'live' as const, viewId: ROOM, epoch: 2 }
  const back = { ...room, phase: 'syncing' as const, requestedViewId: 'home' }
  const ends: [string, SessionState, unknown[]][] = [
    ['an answer without a grant', { ...home, epoch: 3, grants: undefined }, [false, false, 'home']],
    ['a lost connection', { ...back, phase: 'offline', stale: true, epoch: null }, [false, false, null]],
    ['an outage of Home Assistant', { ...room, available: false }, [false, false, null]],
    ['a sign-out', { ...back, denied: true, stale: true, viewId: null, model: null }, [false, false, null]],
  ]
  for (const [name, end, expected] of ends) {
    store.set(home)
    assert.deepEqual(now(), [false, true, 'home'])
    // The room is asked for and answers, then Home is. A quick visit ends before the room answers.
    for (const visit of [asked, room, back, { ...asked, requestedViewId: 'home' }]) {
      store.set(visit)
      assert.deepEqual(now(), [true, true, 'home'])
    }
    store.set(end)
    assert.deepEqual(now(), expected, name)
    store.set(room)
    assert.equal(homeActs.get(), false, name + ' is not undone by a room')
  }
})

test('without a link a door is last known at once, and every other state steps back only when that lasts', async () => {
  const { homeView, lapsed, notice, session, view } = await import('../src/shell/runtime.ts')
  const store = session.state as Writable<SessionState>
  const model = (state: string) => ({
    a: { label: 'Made-up door', group: 'garage', kind: 'cover', state, attributes: { device_class: 'garage' } },
    b: { label: 'Made-up lamp', group: 'lights', kind: 'light', state: 'on', attributes: {} },
  })
  const live: SessionState = {
    ...store.get(), phase: 'live', available: true, stale: false, denied: false, asking: false, requestedViewId: 'home', viewId: 'home', model: model('closed'), epoch: 11,
  }
  const now = () => [!!notice.get(), ...view.get().entries.map(entry => !!entry.gone), lapsed.get()]
  const down = { ...live, phase: 'offline' as const, stale: true, epoch: null }
  const fresh = { ...live, epoch: 12, model: model('open') }
  for (const [name, away, ...then] of [
    ['a lost link', down, { ...down, phase: 'connecting' }, { ...down, phase: 'syncing' }],
    // The gateway has Home Assistant again, but its first reading is still on the way.
    ['Home Assistant', { ...live, available: false }, { ...live, phase: 'syncing' }],
  ] as [string, ...SessionState[]][]) {
    store.set(live)
    assert.deepEqual(now(), [false, false, false, false], name)
    store.set(away)
    assert.deepEqual(now(), [true, true, false, false], name + ': the door at once')
    assert.equal(homeView.get().entries[0]?.gone, undefined, name + ': Home warns in its header')
    // A short break: nothing blinks.
    mock.timers.tick(2999)
    assert.equal(lapsed.get(), false, name)
    store.set(fresh)
    mock.timers.tick(10_000)
    assert.deepEqual(now(), [false, false, false, false], name + ': over in time')

    store.set(live)
    store.set(away)
    // The steps of another try do not start the wait again.
    for (const step of then) {
      mock.timers.tick(1000)
      store.set(step)
    }
    mock.timers.tick(3000 - 1000 * then.length)
    assert.deepEqual(now(), [true, true, false, true], name + ': all of it after three seconds')
    // The socket is open. Only the first reading counts, and then all of it at once.
    store.set({ ...then.at(-1)!, available: true })
    assert.deepEqual(now(), [true, true, false, true], name)
    store.set(fresh)
    assert.deepEqual(now(), [false, false, false, false], name)
    assert.equal(view.get().entries[0].state, 'open')
  }
})

test('every color that tells a state steps back, and the notice keeps its own', () => {
  const styles = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const roles = styles.slice(styles.indexOf('--ok:'), styles.indexOf('--alarm:')).match(/--[a-z-]+(?=:)/g) ?? []
  assert.ok(roles.length >= 12)
  const [rule, body] = /\n([^\n]*\.gone,\n[^{]*)\{([^}]*)\}/.exec(styles)!.slice(1)
  for (const role of [...roles.filter(role => role !== '--unknown'), '--primary', '--ink']) assert.match(body, new RegExp(role + ': var\\(--(?:muted|high)\\);'), role)
  assert.equal(rule.replace(/\s+/g, ' ').trim(), '.gone, .lapsed :is(.home, .room, .detail) > :not(.line, .banner, .detail)')
  // A dress and the yard paint some states in colors of their own.
  const own = (file: string) => readFileSync(new URL(`../src/styles/${file}.css`, import.meta.url), 'utf8')
  const painted = [...own('christmas').matchAll(/^\[data-palette='christmas'\] ([^{}\n]*(?:\.warm|\.tick)[^{}\n]*) \{/gm)].map(([, selector]) => selector)
  assert.equal(painted.length, 5)
  for (const selector of painted) assert.ok(selector.startsWith('main:not(.lapsed) '), selector)
  assert.match(own('yard'), /\n\.lapsed \[data-yard\] \{ --lit: var\(--muted\);/)
  // A lamp stands in its own color, which is no role.
  const device = readFileSync(new URL('../src/views/DeviceDetail.svelte', import.meta.url), 'utf8')
  assert.ok(device.includes("style:--fill={kind === 'light' && !$lapsed ? "), 'the color of a lamp')
  const app = readFileSync(new URL('../src/App.svelte', import.meta.url), 'utf8')
  assert.ok(app.includes('<main class:theming={$themeOpen} class:lapsed={$lapsed}>'), 'one mark for whatever is on view')
})
