import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { createRawSnippet } from 'svelte'
import { render } from 'svelte/server'
import { bindRoom } from '../src/core/device-controls.ts'
import type { Model } from '../src/core/protocol.ts'
import type { SessionState } from '../src/core/session.ts'
import { readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { roomLayout, shadePresets } from '../src/core/room-sections.ts'
import { devicePress } from '../src/views/device-press.ts'
import { BOUNCE_MS, HOLD_MS, levelAt, levelSlide, notSent, REPEAT_MS, tileHold, tilePress } from '../src/views/room-gestures.ts'
import { said } from './said.ts'

// Every label and reading is made up. The runtime, photo and lock buttons are stand-ins, so rendering opens no session.
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    const module = (source: string) => ({ format: 'module' as const, shortCircuit: true, source })
    if (pathname.endsWith('/shell/runtime.ts')) {
      return module(`import { writable } from 'svelte/store'; export const [detail, lapsed] = [writable(null), writable(false)]; export const now = writable(${Date.parse('2031-01-06T12:00:00Z')})`)
    }
    // The keys of a thermostat have their own tests.
    if (pathname.endsWith('/core/thermostat-connection.ts')) return module('export const connectThermostats = () => {}')
    if (!pathname.endsWith('.svelte')) return next(url, context)
    const source = /\/(Photo|EntryControls)\.svelte$/.test(pathname) ? '<i></i>'
      // So have a speaker's track and group, which stand around its keys.
      : pathname.endsWith('/SpeakerRows.svelte') ? '<script>let { children } = $props()</script>{@render children()}'
      : readFileSync(fileURLToPath(url), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', url.endsWith('?viewer') ? "'0'" : "'1'")
    return module(compile(source, { filename: pathname, generate: 'server' }).js.code)
  },
})

beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }))
afterEach(() => mock.timers.reset())

const ROOM = 'rooms/kitchen-dining'
const key = (letter: string) => 'item_' + letter.repeat(24)
const LAMP = key('a')
const FAN = key('b')
const SCENE = key('c')
const BOX = { left: 100, width: 400, top: 200, bottom: 260 }
const MODEL: Model = {
  [LAMP]: { label: 'Made-up lamp', group: 'lights', kind: 'light', state: 'on', attributes: { brightness: 128 } },
  [FAN]: { label: 'Made-up fan', group: 'fans', kind: 'fan', state: 'on', attributes: { percentage: 33, percentage_step: 100 / 3 } },
  [SCENE]: { label: 'Made-up scene', group: 'scenes', kind: 'scene', state: 'unknown', attributes: {} },
}
const ALL = [LAMP + '.set', LAMP + '.level', FAN + '.set', FAN + '.level', SCENE + '.activate']

function room(grants: readonly string[] = ALL, model = MODEL) {
  const calls: [string, Model][] = []
  const binding = bindRoom(ROOM, (id, args) => { calls.push([id, args]); return 'request' }, true)
  const cache: EntryCache = new WeakMap()
  const update = (next = model, patch: Partial<SessionState> = {}, allowed = grants) => {
    const state: SessionState = {
      phase: 'live', requestedViewId: ROOM, viewId: ROOM, epoch: 7, seq: 0, model: next, display: next,
      available: true, stale: false, denied: false, controlsEnabled: true, pendingActions: [], feedback: null,
      stats: { reconnects: 0, lastReconnectMs: null, resyncs: 0, dropped: 0 }, ...patch,
    }
    const { entries } = readView(ROOM, next, cache)
    const controls = binding.update(state, entries, allowed)
    return { controls, get: (id: string) => entries.find(entry => entry.key === id) as Entry }
  }
  return { calls, update, clear: binding.clear }
}

const target = Object.assign(new EventTarget(), { focus() {} })
const at = (clientX: number, clientY = 230, more = {}) => ({
  isTrusted: true, isPrimary: true, pointerId: 1, button: 0, detail: 1, currentTarget: target, clientX, clientY, preventDefault() {}, ...more,
}) as unknown as PointerEvent

function sliding(id: string, setup = room()) {
  const now = setup.update()
  const shown: (number | null)[] = []
  const sent: number[] = []
  const lost: string[] = []
  const slide = levelSlide((percent, why) => { shown.push(percent); if (why) lost.push(why) }, percent => sent.push(percent))
  slide.down(at(300), now.get(id), now.controls, BOX)
  return { ...setup, slide, shown, sent, lost, now }
}

test('a slide previews under the finger and sends one level on release', () => {
  const { slide, shown, sent, calls } = sliding(LAMP)
  slide.move(at(306))
  assert.deepEqual(shown, [])
  for (const x of [320, 400, 380]) slide.move(at(x))
  assert.deepEqual(shown, [55, 75, 70])
  assert.deepEqual(calls, [])
  assert.equal(slide.up(at(380)), true)
  assert.equal(slide.up(at(380)), false)
  assert.deepEqual(calls, [[LAMP + '.level', { percent: 70 }]])
  assert.equal(shown.at(-1), null)
  assert.deepEqual(sent, [70], 'the tile keeps showing what it asked for')
})

test('a slide on the switching part of a tile never switches it, even back where it began', () => {
  const { slide, now, calls } = sliding(LAMP)
  const { press, move, invoke, rest } = tilePress()
  const toggle = () => now.controls.power(now.get(LAMP))?.invoke()
  const step = (x: number) => { move(at(x)); slide.move(at(x)) }
  press(at(300, 230, { timeStamp: 1000 }), toggle, true)
  step(340)
  step(301)
  assert.equal(slide.up(at(301)), false)
  invoke(at(301, 230, { timeStamp: 1200 }), toggle)
  assert.deepEqual(calls, [], 'back at the reported level')
  slide.down(at(300), now.get(LAMP), now.controls, BOX)
  press(at(300, 230, { timeStamp: 2000 }), toggle, true)
  step(400)
  const release = at(400, 230, { timeStamp: 2300 })
  if (slide.up(release)) rest(release)
  invoke(release, toggle)
  // The finger bounces: the light must not go off just after its level was set.
  press(at(400, 230, { timeStamp: 2400 }), toggle, true)
  invoke(at(400, 230, { timeStamp: 2450 }), toggle)
  assert.deepEqual(calls, [[LAMP + '.level', { percent: 75 }]])
})

test('the second tap of a double tap does nothing, and the next real tap works', () => {
  const hits: string[] = []
  const { press, invoke } = tilePress()
  const tap = (timeStamp: number, name: string) => {
    press(at(10, 10, { timeStamp }), () => hits.push(name), true)
    invoke(at(10, 10, { timeStamp: timeStamp + 60 }), undefined)
  }
  tap(1000, 'on')
  // The light has already answered, so an unguarded second tap would switch it back off.
  tap(1250, 'off')
  tap(1060 + REPEAT_MS - 1, 'off')
  tap(1060 + REPEAT_MS, 'off, on purpose')
  assert.deepEqual(hits, ['on', 'off, on purpose'])
  // Details send nothing, so they open at once and hold nothing else up.
  const look = (timeStamp: number) => {
    press(at(10, 10, { timeStamp }), () => hits.push('details'), false)
    invoke(at(10, 10, { timeStamp: timeStamp + 60 }), undefined)
  }
  look(1900)
  look(2000)
  tap(1860 + REPEAT_MS, 'on again')
  assert.deepEqual(hits.slice(2), ['details', 'details', 'on again'])
})

test('another button of the tile works soon after a slide, but not for a finger that bounces', () => {
  const hits: string[] = []
  const { press, invoke, rest } = tilePress()
  const play = Object.assign(new EventTarget(), { focus() {} })
  const tap = (timeStamp: number, name: string, currentTarget = target) => {
    press(at(10, 10, { timeStamp, currentTarget }), () => hits.push(name), true)
    invoke(at(10, 10, { timeStamp: timeStamp + 60, currentTarget }), undefined)
  }
  // A slide on the name just set the volume. Play is a button beside it, where the slide can end.
  rest(at(200, 230, { timeStamp: 1000 }))
  tap(1000 + BOUNCE_MS - 1, 'bounce', play)
  tap(1000 + BOUNCE_MS, 'play', play)
  tap(1060 + BOUNCE_MS + REPEAT_MS - 1, 'double tap', play)
  tap(1060 + BOUNCE_MS + REPEAT_MS, 'pause', play)
  assert.deepEqual(hits, ['play', 'pause'])
})

test('a caption can hand a touch slide to the button without losing the preview', () => {
  const { slide, shown, calls } = sliding(LAMP)
  slide.move(at(320))
  slide.lost(at(320, 230, { target: new EventTarget() }))
  slide.lost(at(320, 230, { target, pointerId: 2 }))
  assert.deepEqual(shown, [55])
  slide.up(at(380))
  assert.deepEqual(calls, [[LAMP + '.level', { percent: 70 }]])
})

test('taps, scrolls, diagonals, exits and cancelled or foreign pointers send nothing', () => {
  const paths: [string, (slide: ReturnType<typeof levelSlide>) => void][] = [
    ['tap', s => s.up(at(300))],
    ['jitter', s => { s.move(at(308, 236)); s.up(at(308, 236)) }],
    ['scroll, then sideways', s => { s.move(at(303, 245)); s.move(at(480, 245)); s.up(at(480, 245)) }],
    ['steep diagonal', s => { s.move(at(314, 239)); s.up(at(314, 239)) }],
    ['left the tile', s => { s.move(at(400)); s.move(at(400, 320)); s.move(at(400)); s.up(at(400)) }],
    ['button lost capture', s => { s.move(at(400)); s.lost(at(400, 230, { target })); s.up(at(400)) }],
    ['capture refused', s => { s.move(at(400, 230, { currentTarget: { setPointerCapture() { throw new Error() } } })); s.up(at(400)) }],
    ['pointercancel', s => { s.move(at(400)); s.cancel(); s.up(at(400)) }],
    ['another pointer', s => { s.move(at(400, 230, { pointerId: 2 })); s.up(at(400, 230, { pointerId: 2 })) }],
    ['synthetic', s => { s.move(at(400, 230, { isTrusted: false })); s.up(at(400)) }],
    ['back to the start', s => { s.move(at(400)); s.up(at(300)) }],
  ]
  for (const [name, act] of paths) {
    const { slide, calls, shown, sent } = sliding(LAMP)
    act(slide)
    assert.deepEqual(calls, [], name)
    assert.deepEqual(sent, [], name)
    assert.ok(!shown.length || shown.at(-1) === null, name + ' leaves no preview')
  }
  const second = sliding(LAMP)
  second.slide.move(at(400))
  second.slide.down(at(200, 230, { isPrimary: false, pointerId: 2 }), second.now.get(LAMP), second.now.controls, BOX)
  second.slide.up(at(400))
  assert.deepEqual(second.calls, [], 'a second finger drops the slide')
})

test('zero uses the power grant, and without it the slide stops at the lowest level', () => {
  for (const id of [LAMP, FAN]) {
    const { slide, calls } = sliding(id)
    slide.move(at(200))
    slide.up(at(20))
    assert.deepEqual(calls, [[id + '.set', { on: false }]])
  }
  for (const [id, percent] of [[LAMP, 1], [FAN, 33]] as const) {
    const { slide, calls } = sliding(id, room([id + '.level']))
    slide.move(at(200))
    slide.up(at(20))
    // The fan already runs at its lowest speed, so there is nothing to send.
    assert.deepEqual(calls, id === FAN ? [] : [[id + '.level', { percent }]])
  }
})

test('a fan snaps to its own speeds and a level never leaves 0 to 100', () => {
  const { slide, calls, shown } = sliding(FAN)
  slide.move(at(360))
  slide.move(at(470))
  slide.up(at(490))
  assert.deepEqual(shown.slice(0, 2), [66, 100])
  assert.deepEqual(calls, [[FAN + '.level', { percent: 100 }]])
  assert.deepEqual([-50, 100, 101, 300, 500, 900].map(x => levelAt(x, BOX, undefined, true)), [0, 0, 0, 50, 100, 100])
  assert.equal(levelAt(100, BOX), 1)
  assert.equal(levelAt(300, { left: 0, width: 0 }), 1)
})

test('an absent grant, a pending change or a lost link never starts a slide', () => {
  for (const [grants, patch] of [
    [[], {}], [[LAMP + '.set'], {}], [ALL, { pendingActions: [LAMP + '.set'] }], [ALL, { controlsEnabled: false }], [ALL, { stale: true }],
  ] as [string[], Partial<SessionState>][]) {
    const { calls, update } = room(grants)
    const { controls, get } = update(MODEL, patch)
    const slide = levelSlide(() => assert.fail('no preview'))
    slide.down(at(300), get(LAMP), controls, BOX)
    slide.move(at(400))
    slide.up(at(400))
    assert.deepEqual(calls, [])
  }
})

const lamp = (patch: Model): Model => ({ ...MODEL, [LAMP]: { ...(MODEL[LAMP] as Model), ...patch } })

test('new readings do not touch a slide, and its release sends the chosen level once', () => {
  for (const [name, readings] of [
    ['fading', [100, 60, 20].map(brightness => [lamp({ attributes: { brightness } }), {}])],
    ['turned off', [[lamp({ state: 'off', attributes: {} }), {}]]],
    ['a new snapshot', [[MODEL, { epoch: 8 }]]],
  ] as [string, [Model, Partial<SessionState>][]][]) {
    const setup = sliding(LAMP)
    setup.slide.move(at(400))
    for (const [model, patch] of readings) {
      const next = setup.update(model, patch)
      setup.slide.check(next.get(LAMP), next.controls)
    }
    assert.deepEqual(setup.shown, [75], name)
    assert.ok(setup.slide.up(at(400)), name)
    assert.deepEqual(setup.calls, [[LAMP + '.level', { percent: 75 }]], name)
    assert.equal(setup.slide.up(at(400)), false)
    assert.deepEqual(setup.shown, [75, 75, null], name)
    assert.deepEqual(setup.lost, [], name)
  }
})

test('the release is judged by the reading of that moment', () => {
  // Back to where the slide began. The lamp has gone elsewhere, so that is a change.
  const back = sliding(LAMP)
  back.slide.move(at(400))
  const dimmed = back.update(lamp({ attributes: { brightness: 26 } }))
  back.slide.check(dimmed.get(LAMP), dimmed.controls)
  back.slide.up(at(300))
  assert.deepEqual(back.calls, [[LAMP + '.level', { percent: 50 }]])
  // Off under the finger, and let go at zero: the power grant must not turn it on again.
  const off = sliding(LAMP)
  off.slide.move(at(400))
  const dark = off.update(lamp({ state: 'off', attributes: {} }))
  off.slide.check(dark.get(LAMP), dark.controls)
  assert.equal(off.slide.up(at(100)), false)
  assert.deepEqual(off.calls, [])
})

test('only a device that can no longer be set, or a cut-off slide, sends nothing, and it says why', () => {
  for (const [words, act] of [
    ['Not sent · Unavailable', s => s.update(lamp({ state: 'unavailable', attributes: {} }))],
    ['Not sent · Unavailable', s => s.update(MODEL, {}, [LAMP + '.set'])], // on, but its level is no longer granted
    ['Not sent · Not allowed here', s => s.update(MODEL, {}, [FAN + '.level'])],
    ['Not sent · Connection lost', s => s.update(MODEL, { stale: true })],
    ['Not sent · Connection lost', s => s.update(MODEL, { controlsEnabled: false })],
  ] as [string, (s: ReturnType<typeof sliding>) => ReturnType<ReturnType<typeof room>['update']>][]) {
    const setup = sliding(LAMP)
    setup.slide.move(at(400))
    const next = act(setup)
    setup.slide.check(next.get(LAMP), next.controls)
    assert.deepEqual(setup.lost, ['blocked'], words)
    assert.equal(notSent('blocked', next.get(LAMP), next.controls), words)
    // It comes back before the finger lifts. That slide is over.
    const again = setup.update()
    setup.slide.check(again.get(LAMP), again.controls)
    setup.slide.up(at(400))
    assert.deepEqual(setup.calls, [], words)
  }
  const cut = sliding(LAMP)
  cut.slide.move(at(400))
  cut.slide.cancel('broken')
  assert.deepEqual(cut.lost, ['broken'])
  assert.equal(notSent('broken', cut.now.get(LAMP), cut.now.controls), 'Not sent · Try again')
  // A finger that leaves the tile, and a tap that never became a slide, are nobody's loss.
  const away = sliding(LAMP)
  away.slide.move(at(400))
  away.slide.move(at(400, 400))
  const tap = sliding(LAMP)
  tap.slide.cancel('broken')
  assert.deepEqual([...away.lost, ...tap.lost], [])
  // The room has gone, and with it every handle.
  const left = sliding(LAMP)
  left.slide.move(at(400))
  left.clear()
  left.slide.up(at(400))
  assert.deepEqual(left.calls, [])
  const steady = sliding(LAMP)
  steady.slide.move(at(400))
  const fan = { ...MODEL, [FAN]: { ...(MODEL[FAN] as Model), state: 'off' } }
  const next = steady.update(fan)
  steady.slide.check(next.get(LAMP), next.controls)
  steady.slide.up(at(400))
  assert.deepEqual(steady.calls, [[LAMP + '.level', { percent: 75 }]], 'an unrelated change keeps the slide')
})

function holding() {
  const root = new EventTarget()
  const events: string[] = []
  const hold = tileHold(() => root)
  const { press, move, cancel, invoke } = devicePress()
  const down = (event = at(10, 10)) => {
    press(event, () => events.push('write'))
    hold.down(event, () => events.push('open'), () => cancel(event))
  }
  const release = (event = at(10, 10)) => { hold.stop(); invoke(event, undefined) }
  const click = (detail: number) => {
    const event = Object.assign(new Event('click', { cancelable: true }), {})
    Object.defineProperty(event, 'detail', { value: detail })
    root.dispatchEvent(event)
    return event.defaultPrevented
  }
  return { root, events, hold, move, down, release, click }
}

test('a hold opens details once, never writes and swallows only its own release', () => {
  const { root, events, hold, down, release, click } = holding()
  down()
  mock.timers.tick(HOLD_MS - 1)
  assert.deepEqual(events, [] as string[])
  mock.timers.tick(1)
  assert.deepEqual(events, ['open'])
  hold.menu(at(10, 10), () => events.push('open'))
  assert.equal(click(0), false, 'a keyboard click still works')
  assert.equal(click(1), true)
  assert.equal(click(1), false)
  release()
  assert.deepEqual(events, ['open'], 'the release and a late long press add nothing')
  down()
  mock.timers.tick(HOLD_MS)
  root.dispatchEvent(new Event('pointerdown'))
  assert.equal(click(1), false, 'a new press is not swallowed')
})

test('a short press acts, and movement, release or teardown ends a hold', () => {
  const { events, hold, move, down, release } = holding()
  down()
  mock.timers.tick(HOLD_MS - 1)
  release()
  mock.timers.tick(HOLD_MS)
  assert.deepEqual(events.splice(0), ['write'])
  down()
  for (const step of [move, hold.move]) step(at(10, 30))
  hold.menu(at(10, 30), () => events.push('open'))
  mock.timers.tick(HOLD_MS)
  release(at(10, 30))
  assert.deepEqual(events, [] as string[], 'a scroll neither opens nor writes')
  down()
  hold.stop()
  mock.timers.tick(HOLD_MS)
  down(at(10, 10, { isTrusted: false }))
  down(at(10, 10, { button: 2 }))
  mock.timers.tick(HOLD_MS)
  assert.deepEqual(events, [] as string[])
  hold.menu(at(10, 10), () => events.push('open'))
  assert.deepEqual(events, ['open'], 'right click and the menu key open details')
})

test('Android reporting its long press first opens details once', () => {
  const { events, hold, down, release } = holding()
  down()
  hold.menu(at(10, 10), () => assert.fail('the press already knows its tile'))
  mock.timers.tick(HOLD_MS)
  release()
  assert.deepEqual(events, ['open'])
})

const { default: DeviceDetail } = await import('../src/views/DeviceDetail.svelte')
const { default: DeviceTile } = await import('../src/views/DeviceTile.svelte')
const { default: YardMap } = await import('../src/views/YardMap.svelte')
const ids = (html: string) => [...html.matchAll(/data-testid="(entry-[^"]+)"/g)].map(match => match[1])

test('a granted scene is one button that runs it, and otherwise the tile only opens details', () => {
  const { update } = room()
  const tile = (id: string, now: ReturnType<typeof update>) => render(DeviceTile, { props: { entry: now.get(id), controls: now.controls } }).body
  assert.deepEqual(ids(tile(SCENE, update())), [`entry-${SCENE}-activate`])
  assert.match(tile(SCENE, update()), /aria-label="Run scene Made-up scene"/)
  assert.deepEqual(ids(tile(SCENE, update(MODEL, {}, []))), [`entry-${SCENE}`])
  const gone = { ...MODEL, [SCENE]: { ...(MODEL[SCENE] as Model), state: 'unavailable' } }
  assert.deepEqual(ids(tile(SCENE, update(gone))), [`entry-${SCENE}`])
  assert.deepEqual(ids(tile(LAMP, update())), [`entry-${LAMP}`, `entry-${LAMP}-power`])
  assert.deepEqual(ids(tile(LAMP, update(MODEL, {}, []))), [`entry-${LAMP}`])
  const refused = update(MODEL, { feedback: { id: 1, actionId: LAMP + '.level', reason: 'rejected' } as unknown as SessionState['feedback'] })
  assert.match(tile(LAMP, refused), /Change refused/, 'a refused slide is reported on its tile')
})

/** What each button of a tile holds: [test ID, shows the icon, shows the name]. */
const buttons = (html: string) => [...html.matchAll(/<button[^>]*data-testid="([^"]+)"[^>]*>([\s\S]*?)<\/button>/g)]
  .map(([, id, inside]) => [id, inside.includes('data-device-icon'), inside.includes('class="name')].map(part =>
    typeof part === 'string' ? part.replace(/^entry-item_[a-z]{24}/, '') || 'details' : part))

test('as on the original, the name switches a device and the icon opens its details', () => {
  const { update } = room()
  const tile = (id: string, now = update(), props = {}) =>
    render(DeviceTile, { props: { entry: now.get(id), controls: now.controls, ...props } }).body
  for (const id of [LAMP, FAN]) {
    assert.deepEqual(buttons(tile(id)), [['details', true, false], ['-power', false, true]])
    assert.match(tile(id), /aria-label="Turn off Made-up/)
    // One fan in the house is wired the other way round.
    assert.deepEqual(buttons(tile(id, undefined, { iconSwitch: true })), [['-power', true, false], ['details', false, true]])
  }
  // With nothing to switch, the whole tile opens details: a viewer, a missing reading or a lost link.
  const whole = [['details', true, true]]
  assert.deepEqual(buttons(tile(LAMP, update(MODEL, {}, []))), whole)
  assert.deepEqual(buttons(tile(LAMP, update(MODEL, { stale: true }))), whole)
  for (const state of [null, 'unavailable', 'unknown']) {
    assert.deepEqual(buttons(tile(LAMP, update({ ...MODEL, [LAMP]: { ...(MODEL[LAMP] as Model), state } }))), whole, String(state))
  }
  // A slide's own command also blocks the switch until it ends.
  const busy = tile(LAMP, update(MODEL, { pendingActions: [LAMP + '.level'] }))
  assert.match(busy, /data-testid="entry-item_a+-power"[^>]*disabled/)
})

const SHADE = key('d')
const SPEAKER = key('e')
const PRESETS = ['f', '0', '1', '2'].map(key)
const SHADES: Model = {
  [SHADE]: { label: 'Made-up shade', group: 'covers', kind: 'cover', state: 'closed', roomOrder: 1, roomSection: '', attributes: { current_position: 0, device_class: 'shade' } },
  ...Object.fromEntries(([['close', 4], ['tilt_open', 1], ['privacy', 3], ['open', 2]] as const).map(([shadeAction, shadeOrder], i) => [PRESETS[i], {
    label: 'Made-up · ' + shadeAction, group: 'scenes', kind: 'scene', state: null, unknown: true, attributes: {}, shade: SHADE, shadeOrder, shadeAction,
  }])),
}
const MOVES = ['shade_open', 'shade_stop', 'shade_close'].map(op => SHADE + '.' + op)
/** The part of each button after its device, whether it is off, and its words. */
const controlsOf = (html: string) => [...html.matchAll(/<button[^>]*class="control[^>]*>[\s\S]*?<\/button>/g)].map(([button]) => [
  /data-testid="entry-[^-]+-([^"]+)"/.exec(button)?.[1], / disabled/.test(button), button.replace(/<[^>]+>/g, '').trim(),
])

test('a state the panel does not know is shown as it came, on the tile and in the sheet, never as On or Off', () => {
  for (const [state, text] of [['21°C', '21°C'], ['warming_up', 'Warming up']]) {
    const now = room().update({ ...MODEL, [LAMP]: { ...(MODEL[LAMP] as Model), state } })
    const props = { entry: now.get(LAMP), controls: now.controls }
    const tile = render(DeviceTile, { props }).body
    assert.ok(tile.includes(`>${text}<`), 'the tile shows ' + text)
    assert.doesNotMatch(tile, /class="device-tile[^"]* active|-power"/, 'the tile neither glows nor offers a switch')
    const sheet = render(DeviceDetail, { props }).body
    assert.ok(sheet.includes(`>${text}<`), 'the sheet shows ' + text)
    assert.doesNotMatch(sheet, /class="key here/, 'neither side is marked as the present one')
    assert.match(sheet, /disabled="" aria-label="Turn on Made-up lamp"/)
    assert.match(sheet, /disabled="" aria-label="Turn off Made-up lamp"/)
  }
  for (const [state, here, other] of [['on', 'on', 'off'], ['off', 'off', 'on']]) {
    const now = room().update({ ...MODEL, [LAMP]: { ...(MODEL[LAMP] as Model), state } })
    const sheet = render(DeviceDetail, { props: { entry: now.get(LAMP), controls: now.controls } }).body
    assert.match(sheet, new RegExp(`class="key here[^>]*Turn ${here} Made-up lamp`))
    assert.match(sheet, new RegExp(`data-testid="device-power" aria-label="Turn ${other} Made-up lamp`))
  }
})

test('a lamp stands in its own color, and in none once its reading is old', async () => {
  const { lapsed } = await import('../src/shell/runtime.ts')
  const entry = room().update(lamp({ details: { color: { hue: 0, saturation: 100 } } })).get(LAMP)
  const fill = () => /class="[^"]*meter[^"]*lamp[^"]*"([^>]*)>/.exec(render(DeviceDetail, { props: { entry } }).body)?.[1]
  assert.match(fill() ?? '', /--fill: ?hsl\(0 100% 62%\)/)
  lapsed.set(true)
  assert.doesNotMatch(fill() ?? '--fill', /--fill/)
  lapsed.set(false)
})

test('the sheet of a thermostat reads what it measures and one target or a pair, and says what is missing', () => {
  // With keys of its own in place of those that ask the gateway.
  const says = (state: string, attributes: Entry['attributes']) => {
    const now = room().update({ stat: said({ label: 'Made-up thermostat', group: 'climate', kind: 'climate', state, attributes }) })
    return render(DeviceDetail, { props: { entry: now.get('stat'), controls: now.controls, adjustments: createRawSnippet(() => ({ render: () => '<i></i>' })) } }).body
      .replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
  }
  assert.equal(says('heat', { current_temperature: 67.44, temperature: 70, hvac_action: 'heating', current_humidity: 45.4 }),
    'Now 67.4° Heating 70° Target temperature · Heat Humidity 45%')
  assert.equal(says('heat_cool', { current_temperature: 70, target_temp_low: 66, target_temp_high: 72.5 }), 'Now 70° Heat cool 66° – 72.5° Target range · Heat cool')
  assert.equal(says('auto', { current_temperature: 20, target_temp_low: 19, target_temp_high: 22.5, unit_of_measurement: '°C' }), 'Now 20°C Auto 19°C – 22.5°C Target range · Auto')
  assert.equal(says('heat', { target_temp_low: 66, target_temp_high: 72.5 }), 'Now Not reported Heat Not reported Target temperature · Heat')
  assert.equal(says('unavailable', { current_temperature: 70, temperature: 68, current_humidity: 45 }), 'Now Not reported Unavailable Not reported Target temperature · Unavailable')
})

test('a grouped shade carries its own scene buttons in the original order, and the room lists them nowhere else', () => {
  const grants = [...MOVES, ...PRESETS.map(id => id + '.activate')]
  const { update } = room(grants, SHADES)
  const now = update()
  const view = readView(ROOM, SHADES)
  const presets = shadePresets(view)
  assert.deepEqual(presets.get(SHADE)?.map(p => p.button), ['tilt_open', 'open', 'privacy', 'close'])
  assert.deepEqual(roomLayout(view, grants, presets).map(s => [s.id, s.entries.length]), [['overview', 1]])
  const scenes = presets.get(SHADE)!.map(p => ({ ...p, entry: now.get(p.entry.key) }))
  const html = render(DeviceTile, { props: { entry: now.get(SHADE), controls: now.controls, presets: scenes, span: 2 } }).body
  assert.deepEqual(controlsOf(html), [['tilt_open', false, 'Tilt Open'], ['open', false, 'Open'], ['privacy', false, 'Privacy'], ['close', false, 'Close']])
  assert.match(html, /aria-label="Tilt Open Made-up shade"/)
  assert.doesNotMatch(html, /class="device-tile[^"]* (active|metered)/, 'a closed shade does not look active')
  // A viewer gets no buttons, and a scene whose shade is not in the room stays an item.
  const viewer = update(SHADES, {}, [])
  assert.deepEqual(controlsOf(render(DeviceTile, { props: { entry: viewer.get(SHADE), controls: viewer.controls, presets: scenes } }).body), [])
  const orphans = Object.fromEntries(PRESETS.map(id => [id, SHADES[id]]))
  assert.equal(shadePresets(readView(ROOM, orphans)).size, 0)
  const bad = { ...SHADES, [PRESETS[0]]: { ...(SHADES[PRESETS[0]] as Model), shadeAction: 'launch' } }
  assert.equal(shadePresets(readView(ROOM, bad)).get(SHADE)?.length, 3)
})

test('a single shade has open, stop and close on its tile, each only when it can run', () => {
  const { update } = room(MOVES, SHADES)
  const tile = (state: string, position: number) => {
    const now = update({ ...SHADES, [SHADE]: { ...(SHADES[SHADE] as Model), state, attributes: { current_position: position, device_class: 'shade' } } })
    return render(DeviceTile, { props: { entry: now.get(SHADE), controls: now.controls } }).body
  }
  assert.deepEqual(controlsOf(tile('closed', 0)).map(([id]) => id), ['shade_open', 'shade_stop', 'shade_close'])
  assert.deepEqual(controlsOf(tile('opening', 40)).map(([, off]) => off), [true, false, false])
  assert.match(tile('open', 60), /class="device-tile[^"]* active[^"]* metered/)
  assert.match(tile('open', 60), /Open · 60%/)
})

test('a shade says that it waits for the answer to its Stop, and for nothing else of its own', () => {
  const { update } = room(MOVES, SHADES)
  const tile = (...pending: string[]) => {
    const moving = { ...SHADES, [SHADE]: { ...(SHADES[SHADE] as Model), state: 'opening', attributes: { current_position: 40, device_class: 'shade' } } }
    const now = update(moving, { pendingActions: pending.map(op => `${SHADE}.${op}`) })
    const html = render(DeviceTile, { props: { entry: now.get(SHADE), controls: now.controls } }).body
    return [/class="value[^>]*>([^<]*)/.exec(html)?.[1], ...controlsOf(html).map(([, off]) => off)]
  }
  assert.deepEqual(tile(), ['Opening · 40%', true, false, false])
  assert.deepEqual(tile('shade_open'), ['Opening · 40%', true, false, true])
  assert.deepEqual(tile('shade_open', 'shade_stop'), ['Waiting for response…', true, true, true])
})

test('a speaker has its volume and play or pause on the tile, and slides from silent to full', () => {
  const speaker = (state: string): Model => ({ [SPEAKER]: { label: 'Made-up speaker', group: 'media', kind: 'media_player', state, attributes: { volume_level: 0.25 } } })
  const { calls, update } = room(['play', 'pause', 'volume'].map(op => SPEAKER + '.' + op), speaker('paused'))
  const tile = (state: string) => {
    const now = update(speaker(state))
    return render(DeviceTile, { props: { entry: now.get(SPEAKER), controls: now.controls } }).body
  }
  assert.deepEqual(controlsOf(tile('paused')).map(([id]) => id), ['volume', 'playback'])
  assert.match(tile('paused'), /aria-label="Play Made-up speaker"/)
  assert.match(tile('playing'), /aria-label="Pause Made-up speaker"/)
  assert.doesNotMatch(tile('playing'), /data-testid="level-/, 'the volume shows only while it is being set')
  const now = update(speaker('playing'))
  const dial = { level: now.controls.volume, power: () => undefined, zero: true }
  for (const [x, percent] of [[100, 0], [500, 100]] as const) {
    const slide = levelSlide(() => {})
    slide.down(at(300), now.get(SPEAKER), dial, BOX)
    slide.move(at(x))
    slide.up(at(x))
    assert.deepEqual(calls.splice(0), [[SPEAKER + '.volume', { percent }]])
  }
})

test('a lock tile says what Home says while the lock moves and when it did not', () => {
  const LOCK = key('9')
  const tile = (pending?: Entry['pending']) => {
    const now = room([], { [LOCK]: { label: 'Made-up lock', group: 'doors', kind: 'lock', state: 'locked', attributes: {} } }).update()
    return render(DeviceTile, { props: { entry: { ...now.get(LOCK), pending }, controls: now.controls } }).body
  }
  assert.match(tile(), />Locked</)
  assert.doesNotMatch(tile(), /class="symbol[^"]* pending|class="issue[ "]/)
  const moving = tile('unlocking')
  assert.match(moving, />Unlocking · Still locked</)
  assert.match(moving, /class="symbol[^"]* pending/)
  assert.doesNotMatch(moving, /class="issue[ "]/)
  const failed = tile('error')
  assert.match(failed, />Error · Still locked</, 'a failed request also says how the door is')
  assert.match(failed, /class="issue[ "]/)
  assert.doesNotMatch(failed, /class="symbol[^"]* pending/)
})

test('a button without its own grant is not shown at all', () => {
  const buttons = (grants: string[], model: Model = SHADES, id = SHADE) => {
    const now = room(grants, model).update()
    const presets = shadePresets(readView(ROOM, model)).get(id)?.map(p => ({ ...p, entry: now.get(p.entry.key) }))
    return controlsOf(render(DeviceTile, { props: { entry: now.get(id), controls: now.controls, presets } }).body).map(([name]) => name)
  }
  const [close, tilt] = PRESETS.map(id => id + '.activate')
  assert.deepEqual(buttons([tilt, close]), ['tilt_open', 'close'])
  assert.deepEqual(buttons([close]), ['close'])
  // With no scene granted, the shade's own granted moves take their place.
  assert.deepEqual(buttons([MOVES[0], MOVES[2]]), ['shade_open', 'shade_close'], 'no Stop without its grant')
  assert.deepEqual(buttons([SHADE + '.position', SHADE + '.tilt']), [], 'the extra room commands add no button to a tile')
  const speaker: Model = { [SPEAKER]: { label: 'Made-up speaker', group: 'media', kind: 'media_player', state: 'paused', attributes: { volume_level: 0.25 } } }
  assert.deepEqual(buttons([SPEAKER + '.volume'], speaker, SPEAKER), ['volume'])
  assert.deepEqual(buttons([SPEAKER + '.play', SPEAKER + '.pause'], speaker, SPEAKER), ['playback'])
  assert.deepEqual(buttons([SPEAKER + '.mute'], speaker, SPEAKER), [])
})

test('the climate tile keeps the humidity the original shows', () => {
  const id = key('3')
  const { update } = room([], { [id]: said({ label: 'Made-up stat', group: 'climate', kind: 'climate', state: 'heat', attributes: { current_temperature: 70, temperature: 68, current_humidity: 39 } }) })
  assert.match(render(DeviceTile, { props: { entry: update().get(id) } }).body.replace(/<!--.*?-->/g, ''), /70° → 68°[\s\S]*<b[^>]*>39%<\/b> humidity/)
})

test('the yard map toggles only with a grant and reports what it cannot show', () => {
  const { update } = room()
  const map = (now: ReturnType<typeof update>) => render(YardMap, {
    props: { entries: [now.get(LAMP)], controls: now.controls, revision: 'day' },
  }).body
  assert.match(map(update()), /aria-pressed="true"/)
  assert.doesNotMatch(map(update(MODEL, {}, [])), /aria-pressed|yard-note/)
  assert.match(map(update(MODEL, { pendingActions: [LAMP + '.set'] })), /Made-up lamp · Updating…/)
})

test('each yard marker shows its own plant, level and state', () => {
  const { update } = room()
  const map = (yard: number, state: string, brightness?: number) => {
    const lamp = { ...(MODEL[LAMP] as Model), group: 'lights', yard, state, attributes: brightness ? { brightness } : {} }
    return render(YardMap, { props: { entries: [update({ ...MODEL, [LAMP]: lamp }).get(LAMP)], revision: 'dusk' } }).body
  }
  const kinds = Array.from({ length: 19 }, (_, i) => map(i + 1, 'off').match(/data-kind="(\w+)"/)?.[1])
  assert.deepEqual(kinds, ['lily', 'calla', 'porch', 'door', 'post', ...Array<string>(8).fill('calla'), ...Array<string>(6).fill('lily')])
  assert.deepEqual([1, 2, 3, 4, 5].map(i => map(i, 'off').match(/All lilies|All callas|Porch|Front door/)?.[0]),
    ['All lilies', 'All callas', 'Porch', 'Front door', undefined], 'only the four shortcuts have a caption')
  assert.match(map(6, 'on', 51), /--level: 20%/)
  assert.match(map(6, 'unavailable'), /data-state="unknown"/)
})

test('the room views compile without warnings', () => {
  for (const name of ['DeviceTile', 'RoomBank', 'Room', 'YardMap']) {
    const source = readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')
    assert.deepEqual(compile(source, { filename: name + '.svelte', generate: 'client' }).warnings.map(warning => warning.code), [], name)
  }
})

test('the viewer build shows the same readings and opens details, with nothing to switch, slide or press', async () => {
  const [Tile, Detail, Slide] = await Promise.all(['DeviceTile', 'DeviceDetail', 'Slider']
    .map(async name => (await import(`../src/views/${name}.svelte?viewer`)).default))
  const now = room().update()
  // Even with controls in hand: the build decides, not the display.
  for (const id of [LAMP, FAN, SCENE]) {
    const html: string = render(Tile, { props: { entry: now.get(id), controls: now.controls } }).body
    assert.deepEqual([...html.matchAll(/data-testid="(entry-[^"]*)"/g)].map(match => match[1]), ['entry-' + id])
    assert.doesNotMatch(html, /aria-pressed|class="[^"]*\b(control|power)\b|\bdisabled\b/)
    assert.match(html, /tile-detail/)
  }
  const lamp: string = render(Tile, { props: { entry: now.get(LAMP), controls: now.controls } }).body
  assert.match(lamp, /style="width:\s*50%/)
  const sheet: string = render(Detail, { props: { entry: now.get(LAMP), controls: now.controls } }).body
  assert.match(sheet, /<strong[^>]*>50%<\/strong>/)
  assert.doesNotMatch(sheet, /<button/)
  const level = { enabled: true, pending: false, note: '', value: 50, invoke() {} }
  const slider: string = render(Slide, { props: { level, of: 'x', shown: 50, name: 'Made-up lamp', text: '50%' } }).body
  assert.match(slider, /--at:\s*0?\.5/)
  assert.doesNotMatch(slider, /<input/)
})
