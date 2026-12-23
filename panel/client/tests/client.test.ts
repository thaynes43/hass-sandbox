import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { EVERYDAY_LAYOUT, resolveOrder, swapSlots } from '../src/core/layout.ts'
import { ROOMS, ROUTES } from '../src/core/router.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DENIED_CLOSE_CODES } from '../src/core/session.ts'
import { planCard } from '../src/core/card.ts'
import { bannerText, paneKind, paneText, showsReadings, staleNotice } from '../src/core/status.ts'
import { roomGlance } from '../src/core/room-glance.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import {
  HOME_GROUP_IDS,
  ROOM_GROUPS,
  clockFace,
  clockText,
  describe,
  isCountingDown,
  isNote,
  parseEntry,
  readView,
  type Entry,
  type EntryCache,
} from '../src/core/view-model.ts'
import { MockNet, read } from './helpers.ts'

// Every value below is made up for the test. Nothing here is household data.

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
const HOME = new Set(HOME_GROUP_IDS)
const ROOM = new Set(ROOM_GROUPS.map(([id]) => id))

function entry(patch: Partial<Entry> = {}): Entry {
  return { key: 'item_001', label: 'Test item', group: 'lights', kind: 'light', state: 'on', attributes: {}, ...patch }
}

function raw(patch: Record<string, unknown> = {}): Record<string, unknown> {
  return { label: 'Test item', group: 'lights', kind: 'light', state: 'on', attributes: {}, ...patch }
}

// Views and navigation

test('the views are exactly home and the twelve rooms, in rail order with their display names', () => {
  assert.deepEqual(
    ROOMS.map(([slug]) => slug),
    [
      'shed',
      'front-yard',
      'back-yard',
      'driveway-garage',
      'entrance',
      'kitchen-dining',
      'living-room',
      'study-foyer',
      'primary',
      'cloffice',
      'kids-bedrooms',
      'bed-bath-beyond',
    ],
  )
  assert.deepEqual(
    ROOMS.map(([, label]) => label),
    [
      'Shed',
      'Front Yard',
      'Back Yard',
      'Driveway & Garage',
      'Entrance',
      'Kitchen & Dining',
      'Living Room',
      'Study & Foyer',
      'Primary',
      'Cloffice',
      'Kids Bedrooms',
      'Bed, Bath, & Beyond',
    ],
  )
  assert.deepEqual(
    ROUTES.flatMap((route) => route.viewId ?? []),
    ['home', ...ROOMS.map(([slug]) => `rooms/${slug}`)],
  )
})

// Entry validation

test('an entry is accepted only in the exact contract shape', () => {
  assert.deepEqual(parseEntry('item_001', raw(), ROOM), entry())
  assert.deepEqual(parseEntry('item_001', raw({ state: null }), ROOM), entry({ state: null }))
  for (const key of ['Item_001', '1item', '', 'item-1', `a${'b'.repeat(40)}`, 'light.kitchen']) {
    assert.equal(parseEntry(key, raw(), ROOM), null)
  }
  for (const patch of [
    { label: 7 },
    { label: '' },
    { group: 'weather' },
    { group: 7 },
    { kind: null },
    { state: 1 },
    { state: undefined },
    { attributes: null },
    { attributes: [] },
  ]) {
    assert.equal(parseEntry('item_001', raw(patch), ROOM), null)
  }
  assert.equal(parseEntry('item_001', null, ROOM), null)
  assert.equal(parseEntry('item_001', 'on', ROOM), null)
  // A Home group is not a room group, and the other way round.
  assert.equal(parseEntry('item_001', raw({ group: 'lights' }), HOME), null)
  assert.notEqual(parseEntry('item_001', raw({ group: 'weather' }), HOME), null)
})

test('only allowlisted attributes with plain values are kept', () => {
  const parsed = parseEntry(
    'item_001',
    raw({
      attributes: {
        brightness: 128,
        message: 'Test message',
        device_class: 'door',
        entity_id: 'light.test',
        entity_picture: '/local/x.png',
        friendly_name: 'Nope',
        temperature: Number.NaN,
        humidity: { nested: true },
        duration: ['0:05:00'],
        current_position: Number.POSITIVE_INFINITY,
      },
    }),
    ROOM,
  )
  assert.deepEqual(parsed?.attributes, { brightness: 128, message: 'Test message', device_class: 'door' })
})

test('a view is read in key order and grouped, and bad entries are skipped, never replaced', () => {
  const model = {
    item_003: raw({ label: 'Third', group: 'sensors', kind: 'sensor', state: '21.5' }),
    item_001: raw({ label: 'First' }),
    bad: 'text',
    item_002: raw({ label: 'Second', state: null }),
    item_004: raw({ group: 'weather' }),
  }
  const view = readView('rooms/shed', model)
  assert.deepEqual(
    view.entries.map((item) => item.label),
    ['First', 'Second', 'Third'],
  )
  assert.deepEqual(Object.keys(view.byGroup), ['lights', 'sensors'])
  assert.equal(view.byGroup.lights.length, 2)
  assert.equal(view.skipped, 2)
  assert.equal(view.viewId, 'rooms/shed')

  // No model is no entries. Nothing is filled in.
  assert.deepEqual(readView('home', null), { viewId: 'home', entries: [], byGroup: {}, skipped: 0 })
  assert.deepEqual(readView(null, model).entries, [])
  assert.deepEqual(readView('home', {}).entries, [])
})

test('a diff keeps the parsed entries it did not touch, and a dense view keeps every entry', () => {
  const cache: EntryCache = new WeakMap()
  const model: Record<string, unknown> = {}
  for (let index = 1; index <= 48; index += 1) {
    model[`item_${String(index).padStart(3, '0')}`] = raw({ label: `Item ${index}`, group: ROOM_GROUPS[index % 9][0] })
  }
  const before = readView('rooms/primary', model, cache)
  assert.equal(before.entries.length, 48)
  assert.equal(before.skipped, 0)

  const after = readView('rooms/primary', { ...model, item_002: raw({ label: 'Item 2', state: 'off' }) }, cache)
  assert.equal(after.entries.length, 48)
  assert.equal(after.entries[0], before.entries[0])
  assert.notEqual(after.entries[1], before.entries[1])
  assert.equal(after.entries[1].state, 'off')
})

// Readings

test('a missing, unavailable or unknown state is never shown as off, closed or clear', () => {
  const kinds = ['light', 'switch', 'binary_sensor', 'lock', 'cover', 'climate', 'sensor', 'fan', 'media_player', 'timer', 'calendar', 'weather', 'camera']
  for (const kind of kinds) {
    for (const state of [null, 'unavailable', 'unknown']) {
      const reading = describe(entry({ kind, state, attributes: { device_class: 'door' } }), NOW)
      assert.equal(reading.value, state === 'unknown' ? 'Unknown' : 'Unavailable', `${kind} ${state}`)
      assert.equal(reading.tone, 'na')
      assert.equal(reading.title, 'Test item')
      assert.equal(reading.detail, '')
    }
  }
})

test('room scenes show activation history and preserve unknown versus unavailable', () => {
  const scene = (state: string | null, unknown = false) => {
    const item = parseEntry('item_001', raw({ kind: 'scene', group: 'scenes', state, unknown }), ROOM)
    assert.ok(item)
    return describe(item, NOW)
  }
  assert.deepEqual(scene('Dec 30, 2026 · 11:10 PM'), {
    title: 'Test item', value: 'Dec 30, 2026 · 11:10 PM', detail: 'Last activated', tone: 'idle',
  })
  assert.equal(scene(null, true).value, 'Unknown')
  assert.equal(scene(null).value, 'Unavailable')
  assert.equal(scene(null).detail, '')
  assert.equal(scene(null, true).tone, 'na')
})

test('a scene outside the scenes group keeps its generic reading', () => {
  const read = (state: string | null) => {
    const item = parseEntry('item_001', raw({ kind: 'scene', group: 'sensors', state, unknown: true }), ROOM)
    assert.ok(item)
    return describe(item, NOW)
  }
  assert.deepEqual(read('on'), { title: 'Test item', value: 'On', detail: '', tone: 'on' })
  assert.equal(read(null).value, 'Unavailable')
})

test('readings use the entry state and attributes and nothing else', () => {
  const read = (patch: Partial<Entry>) => describe(entry(patch), NOW)
  assert.deepEqual(read({ attributes: { brightness: 128 } }), { title: 'Test item', value: 'On', detail: '50%', tone: 'on' })
  assert.deepEqual(read({ state: 'off', attributes: { brightness: 128 } }), { title: 'Test item', value: 'Off', detail: '', tone: 'idle' })
  // No brightness sent: none is shown.
  assert.equal(read({}).detail, '')
  assert.deepEqual(read({ kind: 'fan', attributes: { percentage: 66 } }).detail, '66%')

  assert.equal(read({ kind: 'binary_sensor', attributes: { device_class: 'door' } }).value, 'Open')
  assert.equal(read({ kind: 'binary_sensor', state: 'off', attributes: { device_class: 'garage_door' } }).value, 'Closed')
  assert.equal(read({ kind: 'binary_sensor', state: 'off', attributes: { device_class: 'motion' } }).value, 'Clear')
  assert.equal(read({ kind: 'binary_sensor', state: 'off' }).value, 'Off')

  assert.equal(read({ kind: 'sensor', state: '21.46', attributes: { unit_of_measurement: '°C' } }).value, '21.5°C')
  assert.equal(read({ kind: 'sensor', state: '412', attributes: { unit_of_measurement: 'ppm' } }).value, '412 ppm')
  assert.equal(read({ kind: 'sensor', state: 'Test menu text' }).value, 'Test menu text')
  assert.equal(read({ kind: 'lock', state: 'locked' }).tone, 'idle')
  assert.equal(read({ kind: 'lock', state: 'unlocked' }).tone, 'on')
  assert.deepEqual(read({ kind: 'cover', state: 'open', attributes: { current_position: 40 } }), {
    title: 'Test item',
    value: 'Open',
    detail: '40%',
    tone: 'on',
  })

  assert.deepEqual(
    read({
      kind: 'climate',
      state: 'heat',
      attributes: { current_temperature: 19.5, temperature: 21, hvac_action: 'heating', current_humidity: 40 },
    }),
    { title: 'Test item', value: '19.5°', glance: '19.5° → 21°', detail: 'Heating to 21° · 40% humidity', tone: 'on' },
  )
  assert.equal(read({ kind: 'climate', state: 'off' }).value, 'Off')

  assert.deepEqual(
    read({ kind: 'media_player', state: 'playing', attributes: { media_title: 'Test song', media_artist: 'Test band', volume_level: 0.3 } }),
    { title: 'Test song', value: 'Playing', detail: 'Test band · Test item · Volume 30%', tone: 'on' },
  )
  assert.equal(read({ kind: 'media_player', state: 'idle' }).title, 'Test item')
  assert.equal(read({ kind: 'weather', state: 'partlycloudy', attributes: { temperature: 12, humidity: 80 } }).value, '12°')
  assert.equal(read({ kind: 'weather', state: 'sunny' }).value, 'Sunny')
  assert.equal(read({ kind: 'input_text', state: 'ok', attributes: { message: 'Test message' } }).detail, 'Test message')
})

test('timers count down from the end the gateway sent, against the local clock', () => {
  const finishes = new Date(NOW + 272_000).toISOString()
  const running = entry({ kind: 'timer', state: 'active', attributes: { finishes_at: finishes, duration: '0:05:00' } })
  assert.equal(isCountingDown(running), true)
  assert.equal(describe(running, NOW).value, '4:32')
  assert.equal(describe(running, NOW + 2000).value, '4:30')
  assert.equal(describe(running, NOW + 600_000).value, '0:00')
  assert.match(describe(running, NOW).detail, /^Ends .+ · of 0:05:00$/)

  const paused = entry({ kind: 'timer', state: 'paused', attributes: { remaining: '0:01:10' } })
  assert.equal(isCountingDown(paused), false)
  assert.deepEqual(describe(paused, NOW), { title: 'Test item', value: 'Paused', detail: '0:01:10 left', tone: 'idle' })
  // An active timer with no readable end shows what was sent and does not tick.
  const vague = entry({ kind: 'timer', state: 'active', attributes: { remaining: '0:03:00' } })
  assert.equal(isCountingDown(vague), false)
  assert.equal(describe(vague, NOW).value, '0:03:00')
  assert.equal(describe(entry({ kind: 'timer', state: 'idle' }), NOW).value, 'Idle')
})

test('calendar and attribute times are shown in local time, and unreadable ones as sent', () => {
  const start = new Date(NOW + 3_600_000)
  const event = entry({
    kind: 'calendar',
    state: 'off',
    attributes: { message: 'Test event', start_time: start.toISOString(), end_time: 'later' },
  })
  const reading = describe(event, NOW)
  assert.equal(reading.title, 'Test event')
  assert.equal(reading.value, new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' }).format(start))
  assert.equal(reading.detail, 'until later · Test item')
  assert.equal(describe(entry({ kind: 'calendar', state: 'off' }), NOW).value, 'No start reported')
  assert.equal(clockText('not a time', NOW), 'not a time')
  assert.equal(clockText(undefined, NOW), null)

  const rows = attributeRows(
    entry({ attributes: { brightness: 255, volume_level: 0.5, current_temperature: 20, device_class: 'garage_door', message: 'Hi' } }),
    NOW,
  )
  assert.deepEqual(rows, [
    ['Brightness', '100%'],
    ['Volume', '50%'],
    ['Current temperature', '20°'],
    ['Type', 'Garage door'],
    ['Message', 'Hi'],
  ])
  assert.deepEqual(attributeRows(entry(), NOW), [])
})

// Home order

test('Home groups are one shared Countdown and Timers slot, twelve movable places and three fixed', () => {
  const movable = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  const fixed = EVERYDAY_LAYOUT.fixed.map((slot) => slot.id)
  assert.deepEqual(fixed, ['timers', 'lunch', 'schedule'])
  assert.equal(movable.length, 12)
  assert.deepEqual(movable.slice(0, 3), ['weather', 'music', 'notifications'])
  assert.ok(!movable.includes('countdown'))
  const saved = ['music', 'countdown', 'weather', 'calendar']
  assert.deepEqual(resolveOrder(movable, saved).slice(0, 3), ['music', 'weather', 'calendar'])
  assert.deepEqual([...movable, ...fixed, 'countdown'].sort(), [...HOME_GROUP_IDS].sort())
})

test('a swap exchanges two places, and a fixed or unknown group cannot be moved', () => {
  const order = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  const swapped = swapSlots(order, 'weather', 'board')
  assert.equal(swapped.indexOf('weather'), order.indexOf('board'))
  assert.equal(swapped.indexOf('board'), order.indexOf('weather'))
  assert.deepEqual([...swapped].sort(), [...order].sort())
  assert.deepEqual(swapSlots(swapped, 'board', 'weather'), order)
  for (const fixed of ['timers', 'lunch', 'schedule', 'nope']) assert.deepEqual(swapSlots(order, fixed, 'weather'), order)
  assert.deepEqual(swapSlots(order, 'weather', 'weather'), order)
  assert.notEqual(swapSlots(order, 'weather', 'weather'), order)
})

// Link states

test('a view with no data says why: connecting, offline or not signed in', () => {
  const link = { denied: false, stale: false, phase: 'connecting' as const, available: false }
  assert.equal(paneKind(link), 'connecting')
  assert.equal(paneKind({ ...link, stale: true }), 'offline')
  assert.equal(paneKind({ ...link, stale: true, denied: true }), 'unauthorized')
  for (const kind of ['connecting', 'offline', 'unauthorized'] as const) {
    const [heading, body] = paneText(kind, 'Shed')
    assert.ok(heading.length > 0 && body.length > 0)
  }
  assert.equal(bannerText({ denied: false, stale: false, phase: 'live', available: true }), null)
  assert.match(bannerText({ denied: false, stale: false, phase: 'syncing', available: true }) ?? '', /out of date/)
  assert.match(bannerText({ denied: false, stale: false, phase: 'syncing', available: false }) ?? '', /not answering/)
  assert.match(bannerText({ denied: false, stale: true, phase: 'offline', available: true }) ?? '', /Reconnecting/)
  assert.match(bannerText({ denied: false, stale: false, phase: 'live', available: false }) ?? '', /not answering/)
  assert.match(bannerText({ denied: true, stale: true, phase: 'offline', available: true }) ?? '', /signed out/)
})

test('a refusal close code marks the session denied until a snapshot is accepted', () => {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, newRequestId: () => `r${++next}`, random: () => 1 })
  const state = () => read(session.state)
  session.start()
  assert.equal(state().denied, false)

  // A plain failure is offline, not refused.
  net.last.handlers.onClose(1006)
  assert.equal(state().denied, false)
  assert.equal(state().stale, true)

  for (const code of DENIED_CLOSE_CODES) {
    mock.timers.tick(2000)
    net.last.open()
    net.last.handlers.onClose(code)
    assert.equal(state().denied, true)
    assert.equal(state().model, null)
  }
  // A close with no code, such as the client's own timeout, says nothing new.
  mock.timers.tick(2000)
  net.last.drop()
  assert.equal(state().denied, true)

  // It keeps retrying, and the first accepted snapshot clears it.
  mock.timers.tick(2000)
  net.last.open()
  const hello = net.last.sent[0]
  net.last.push({ type: 'snapshot', requestId: hello.requestId, viewId: 'home', epoch: 1, seq: 0, available: true, model: {}, schemaVersion: 1 })
  assert.equal(state().denied, false)
  assert.equal(state().phase, 'live')
  session.stop()
})

function liveSession() {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({ connect: net.connect, newRequestId: () => `r${++next}`, random: () => 1 })
  session.start()
  net.last.open()
  const model = { item_001: raw({ group: 'weather', kind: 'weather', state: 'sunny' }) }
  net.last.push({ type: 'snapshot', requestId: net.last.sent[0].requestId, viewId: 'home', epoch: 1, seq: 0, available: true, model, schemaVersion: 1 })
  return { net, session, state: () => read(session.state) }
}

test('a disconnect with readings on screen shows the notice in every mode, Arrange included', () => {
  const { net, session, state } = liveSession()
  assert.equal(staleNotice(state(), 'home'), null)

  net.last.drop()
  // The readings of the same view are kept, and the notice goes with them.
  assert.equal(showsReadings(state(), 'home'), true)
  assert.match(staleNotice(state(), 'home') ?? '', /Reconnecting/)
  // Another view has nothing of its own to show, so it gets the pane, not the notice.
  assert.equal(showsReadings(state(), 'rooms/shed'), false)
  assert.equal(staleNotice(state(), 'rooms/shed'), null)
  assert.equal(staleNotice(state(), null), null)
  session.stop()

  // The header takes the notice from the link alone and draws it outside the Arrange branch.
  const app = readFileSync(join(import.meta.dirname, '..', 'src', 'App.svelte'), 'utf8')
  assert.doesNotMatch(app, /arrange[^\n]*staleNotice|staleNotice[^\n]*arrange/i)
  const notice = app.indexOf('data-testid="stale-banner"')
  const guard = app.lastIndexOf('{#if', notice)
  assert.ok(notice > 0 && guard > 0)
  assert.equal(app.slice(guard, app.indexOf('}', guard) + 1), '{#if banner}')
  assert.equal(app.slice(0, guard).split('{#if').length, app.slice(0, guard).split('{/if}').length)
})

test('readings stay marked out of date after upstream answers again, until a full model lands', () => {
  const { net, session, state } = liveSession()
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  assert.match(staleNotice(state(), 'home') ?? '', /not answering/)

  net.last.push({ type: 'heartbeat', id: 'h2', available: true })
  assert.equal(state().phase, 'syncing')
  assert.equal(showsReadings(state(), 'home'), true)
  assert.match(staleNotice(state(), 'home') ?? '', /out of date/)

  // The gateway's fresh snapshot answers the latest request under a newer epoch.
  const request = net.last.sent.findLast((frame) => frame.type === 'view' || frame.type === 'hello')
  assert.ok(request)
  net.last.push({ type: 'snapshot', requestId: request.requestId, viewId: 'home', epoch: 2, seq: 0, available: true, model: {}, schemaVersion: 1 })
  assert.equal(state().phase, 'live')
  assert.equal(staleNotice(state(), 'home'), null)
  session.stop()
})

test('a refused display keeps none of the readings it showed while signed in', () => {
  const { net, session, state } = liveSession()
  assert.equal(showsReadings(state(), 'home'), true)
  net.last.handlers.onClose(4401)
  assert.equal(state().denied, true)
  assert.equal(state().model, null)
  assert.equal(state().display, null)
  assert.equal(state().viewId, null)
  assert.equal(showsReadings(state(), 'home'), false)
  assert.equal(staleNotice(state(), 'home'), null)
  assert.equal(paneKind(state()), 'unauthorized')
  assert.deepEqual(readView(state().viewId, state().model).entries, [])
  // A held model alone is never enough while the display is refused.
  assert.equal(showsReadings({ denied: true, model: {}, viewId: 'home' }, 'home'), false)
  session.stop()
})

// Home cards

test('the header clock is local h:mm on a twelve-hour face with no AM or PM', () => {
  assert.equal(clockFace(new Date(2031, 0, 6, 0, 5).getTime()), '12:05')
  assert.equal(clockFace(new Date(2031, 0, 6, 9, 30).getTime()), '9:30')
  assert.equal(clockFace(new Date(2031, 0, 6, 12, 0).getTime()), '12:00')
  assert.equal(clockFace(new Date(2031, 0, 6, 15, 7).getTime()), '3:07')
  assert.equal(clockFace(new Date(2031, 0, 6, 23, 59).getTime()), '11:59')
})

test('a notification with a status flag and message shows the message on Home', () => {
  const notice = entry({ group: 'notifications', kind: 'sensor', state: 'on', attributes: { message: 'Delivery' } })
  assert.equal(describe(notice, NOW).value, 'Delivery')
  assert.equal(describe({ ...notice, state: null }, NOW).value, 'Unavailable')
})

test('a text sensor in lunch, schedule, countdown or notifications reads in its own words', () => {
  const text = 'Made-up line one, then a second clause that runs on. '.repeat(4).trim()
  assert.ok(text.length > 150 && text.length <= 220)
  for (const group of ['lunch', 'schedule', 'countdown', 'notifications']) {
    const note = entry({ group, kind: 'sensor', state: text })
    assert.equal(isNote(note), true, group)
    // Nothing is cut in the reading itself: the card clamps lines, the detail sheet shows all of it.
    assert.deepEqual(describe(note, NOW), { title: 'Test item', value: text, detail: '', tone: 'idle', note: true })
  }
  assert.equal(describe(entry({ group: 'lunch', kind: 'sensor', state: 'made_up_text here' }), NOW).value, 'made_up_text here')
  assert.equal(describe(entry({ group: 'lunch', kind: 'sensor', state: '  ' }), NOW).value, 'Nothing reported')
  assert.equal(describe(entry({ group: 'countdown', kind: 'sensor', state: '12', attributes: { unit_of_measurement: 'days' } }), NOW).value, '12 days')
  // Unavailable is said outright, never left as a blank text. A school card brings its own words for it,
  // so that a fault never reads like a day off.
  const card = { today: '2031-01-06', when: '', title: '', flag: '', note: 'Made-up source is not updating', rows: [] }
  for (const state of [null, 'unavailable', 'error']) {
    const lost = entry({ group: 'lunch', kind: 'sensor', state })
    if (state !== 'error') assert.deepEqual(describe(lost, NOW), { title: 'Test item', value: 'Unavailable', detail: '', tone: 'na' })
    assert.deepEqual(describe({ ...lost, schoolCard: card }, NOW), { title: 'Test item', value: card.note, detail: '', tone: 'na', note: true })
  }
  // Other groups and shaped kinds keep their own readings.
  assert.equal(isNote(entry({ group: 'weather', kind: 'sensor', state: text })), false)
  assert.equal(isNote(entry({ group: 'schedule', kind: 'calendar', state: 'on' })), false)
  assert.equal(isNote(entry({ group: 'countdown', kind: 'sensor', state: '2031-01-06T15:00:00', attributes: { device_class: 'timestamp' } })), false)
})

test('a card gives a text its spare rows, a roomy card two lines a reading, a full card a count', () => {
  const note = (key: string, state: string | null = 'Made-up text') => entry({ key, group: 'lunch', kind: 'sensor', state })
  const plain = (key: string) => entry({ key, group: 'climate', kind: 'climate', state: 'heat' })

  // One text takes every row. A long one moves to the smaller type and gains lines.
  assert.deepEqual(planCard([note('a')], 7, 36), { rows: [{ entry: note('a'), lines: 7, dense: false }], hidden: 0, tall: false })
  const long = note('a', 'x'.repeat(200))
  assert.deepEqual(planCard([long], 2, 36).rows, [{ entry: long, lines: 2, dense: true }])
  assert.deepEqual(planCard([long], 7, 22).rows, [{ entry: long, lines: 9, dense: true }])
  // Several share the rows, and none is dropped while there is a row each.
  assert.deepEqual(planCard([note('a'), note('b')], 4, 22).rows.map((row) => row.lines), [2, 2])
  assert.deepEqual(planCard([note('a'), note('b'), note('c')], 4, 22).rows.map((row) => row.lines), [1, 1, 1])
  const crowded = planCard([note('a'), note('b'), note('c')], 2, 22)
  assert.deepEqual([crowded.rows.length, crowded.hidden], [1, 2])
  // A rearranged generic card gets the same row budget as its slot.
  assert.equal(planCard([note('a')], 3, 32).rows[0].lines, 3)
  const packed = planCard([note('a'), note('b'), note('c'), note('d')], 3, 32)
  assert.deepEqual([packed.rows.length, packed.hidden], [2, 2])
  // An unavailable text still has its row.
  assert.equal(planCard([note('a', null)], 2, 36).rows.length, 1)

  // Readings: two lines each while rows allow, one line when they do not, and a count when they overflow.
  assert.equal(planCard([plain('a'), plain('b')], 4, 22).tall, true)
  assert.equal(planCard([plain('a'), plain('b'), plain('c')], 4, 22).tall, false)
  const full = planCard([plain('a'), plain('b'), plain('c'), plain('d'), plain('e')], 4, 22)
  assert.deepEqual([full.rows.length, full.hidden, full.tall], [3, 2, false])
  assert.deepEqual(planCard([], 4, 22), { rows: [], hidden: 0, tall: false })
  assert.equal(planCard([plain('a'), plain('b')], 3, 32).tall, false)
})

// Home card order for climate, locks and timers (OP1133). Kinds, groups, states and keys below are made up.

const shown = (plan: ReturnType<typeof planCard>): string[] => plan.rows.map((row) => row.entry.key)
const item = (key: string, group: string, kind: string, state: string | null = 'on', attributes: Entry['attributes'] = {}): Entry =>
  entry({ key, label: `Made-up ${key}`, group, kind, state, attributes })
// Rows under the heading where each of the three cards sits by default, and in the smallest place a card can be moved to.
const PLACE = { climate: 3, locks: 4, timers: 6, compact: 2 }

test('a climate card shows both thermostats before the helper sensors, in any place', () => {
  const helper = (n: number) => item(`a${String(n).padStart(2, '0')}`, 'climate', n % 2 ? 'sensor' : 'binary_sensor', n % 2 ? '41' : 'off')
  const first = item('a01', 'climate', 'climate', 'heat', { current_temperature: 68, temperature: 70 })
  const second = item('a12', 'climate', 'climate', 'cool', { current_temperature: 74, temperature: 72 })
  const group = [first, ...[2, 3, 4, 5, 6, 7, 8, 9, 10, 11].map(helper), second, ...[13, 14, 15, 16].map(helper)]
  assert.equal(group.length, 16)

  // Default place: both current and target pairs, and a count of the rest.
  const plan = planCard(group, PLACE.climate, 22)
  assert.deepEqual([shown(plan), plan.hidden], [['a01', 'a12'], 14])
  assert.deepEqual(plan.rows.map((row) => describe(row.entry, NOW).glance), ['68° → 70°', '74° → 72°'])
  // A compact place uses both rows for thermostats. The header still carries the total.
  const compact = planCard(group, PLACE.compact, 22)
  assert.deepEqual([shown(compact), compact.hidden], [['a01', 'a12'], 14])
  const oneZone = planCard(group.filter((each) => each.key !== 'a12'), PLACE.compact, 22)
  assert.deepEqual([shown(oneZone), oneZone.hidden], [['a01'], 14])
  const three = planCard(group, 3, 32)
  assert.deepEqual([shown(three), three.hidden], [['a01', 'a12'], 14])
  // With room for everything the helpers follow in the order they came.
  assert.deepEqual(shown(planCard(group, 40, 22)), ['a01', 'a12', ...group.filter((each) => each.kind !== 'climate').map((each) => each.key)])
  for (const rows of [1, 2, 3, 4, 6, 40]) {
    const each = planCard(group, rows, 22)
    assert.equal(each.rows.length + each.hidden, 16)
  }

  // An unavailable or unknown thermostat keeps its place and says so. It is never dropped or read as off.
  const down = group.map((each) => (each.key === 'a12' ? { ...each, state: 'unavailable', attributes: {} } : each))
  const held = planCard(down, PLACE.climate, 22)
  assert.deepEqual(shown(held), ['a01', 'a12'])
  assert.deepEqual(describe(held.rows[1].entry, NOW), { title: 'Made-up a12', value: 'Unavailable', detail: '', tone: 'na' })
  const blank = group.map((each) => (each.key === 'a01' ? { ...each, state: null } : each))
  assert.deepEqual(shown(planCard(blank, PLACE.climate, 22)), ['a01', 'a12'])
  // A thermostat with no target sent is still first, and shows no pair that was not supplied.
  const bare = [helper(2), item('a03', 'climate', 'climate', 'heat', { current_temperature: 66 })]
  const lone = planCard(bare, PLACE.climate, 22)
  assert.deepEqual(shown(lone), ['a03', 'a02'])
  assert.equal(describe(lone.rows[0].entry, NOW).glance, undefined)
})

test('a locks card puts verified exceptions first and keeps a conflicting summary in detail', () => {
  const group = [
    item('b01', 'locks', 'binary_sensor', 'off', { device_class: 'door' }),
    item('b02', 'locks', 'input_select', 'made_up_choice'),
    item('b03', 'locks', 'lock', 'locked'),
    item('b04', 'locks', 'input_text', 'All locked'),
    item('b05', 'locks', 'lock', 'unlocked'),
    item('b06', 'locks', 'binary_sensor', 'on', { device_class: 'lock' }),
    item('b07', 'locks', 'lock', 'unavailable'),
  ]
  const plan = planCard(group, PLACE.locks, 22)
  assert.deepEqual([shown(plan), plan.hidden, plan.hiddenAttention], [['b05', 'b06', 'b07'], 4, undefined])
  const compact = planCard(group, PLACE.compact, 22)
  assert.deepEqual([shown(compact), compact.hidden, compact.hiddenAttention], [['b05'], 6, 2])
  const all = planCard(group, 40, 22)
  assert.deepEqual(all.rows.map((row) => describe(row.entry, NOW).value), ['Unlocked', 'Unlocked', 'Unavailable', 'Closed', 'Locked', 'Made up choice'])
  assert.deepEqual(all.rows.map((row) => row.entry), [group[4], group[5], group[6], group[0], group[2], group[1]])
  assert.equal(all.hidden, 1)

  // An unreadable summary has no effect on the order or count.
  for (const state of [null, 'unavailable', 'unknown', '', '   ', '__', ' _ _ ']) {
    const empty = group.map((each) => (each.key === 'b04' ? { ...each, state } : each))
    assert.deepEqual(shown(planCard(empty, PLACE.locks, 22)), ['b05', 'b06', 'b07'], String(state))
    assert.deepEqual(shown(planCard(empty, 40, 22)), shown(all), String(state))
  }
  const none = group.filter((each) => each.kind !== 'input_text')
  const plain = planCard(none, PLACE.locks, 22)
  assert.deepEqual([shown(plain), plain.hidden], [['b05', 'b06', 'b07'], 3])
  const recovered = group.map((each) => each.kind === 'lock' ? { ...each, state: 'locked' }
    : each.key === 'b06' ? { ...each, state: 'off' } : each)
  const quiet = planCard(recovered, 40, 22)
  assert.deepEqual([shown(quiet), quiet.hidden], [['b01', 'b03', 'b05', 'b06', 'b07', 'b02', 'b04'], 0])
})

test('a timers card shows on indicators, then running and paused timers, then the other timers', () => {
  const group = [
    item('c01', 'timers', 'timer', 'idle', { duration: '0:10:00' }),
    item('c02', 'timers', 'input_boolean', 'off'),
    item('c03', 'timers', 'sensor', '3'),
    item('c04', 'timers', 'input_boolean', 'on'),
    item('c05', 'timers', 'input_number', '12'),
    item('c06', 'timers', 'input_boolean', 'unavailable'),
    item('c07', 'timers', 'input_text', 'Made-up text'),
    item('c08', 'timers', 'timer', 'active', { finishes_at: '2031-01-06T12:05:00', duration: '0:10:00' }),
    item('c09', 'timers', 'timer', 'paused', { remaining: '0:03:00' }),
  ]
  const plan = planCard(group, PLACE.timers, 36)
  assert.deepEqual([shown(plan), plan.hidden], [['c04', 'c08', 'c09', 'c01', 'c02'], 4])
  const compact = planCard(group, PLACE.compact, 36)
  assert.deepEqual([shown(compact), compact.hidden], [['c04'], 8])
  assert.deepEqual(shown(planCard(group, 40, 36)), ['c04', 'c08', 'c09', 'c01', 'c02', 'c03', 'c05', 'c06', 'c07'])
  // An indicator is shown under its own label and state. Nothing ties it to a timer or names it.
  assert.deepEqual(describe(plan.rows[0].entry, NOW), { title: 'Made-up c04', value: 'On', detail: '', tone: 'on' })
  // An indicator that is off or unavailable is a helper like any other and reads as sent.
  assert.equal(describe(group[5], NOW).value, 'Unavailable')

  // An unavailable or unknown timer is still a timer: after the running ones, before the helpers.
  const down = group.map((each) => (each.key === 'c08' ? { ...each, state: 'unavailable', attributes: {} } : each.key === 'c09' ? { ...each, state: null } : each))
  assert.deepEqual(shown(planCard(down, 40, 36)), ['c04', 'c01', 'c08', 'c09', 'c02', 'c03', 'c05', 'c06', 'c07'])
  // Nothing on and nothing running: the timers lead in the order they came.
  const quiet = group.map((each) => (each.kind === 'timer' ? { ...each, state: 'idle' } : each.key === 'c04' ? { ...each, state: 'off' } : each))
  assert.deepEqual(shown(planCard(quiet, PLACE.timers, 36)), ['c01', 'c08', 'c09', 'c02', 'c03'])
})

test('card order keeps ties as they came, leaves other groups alone and never changes its input', () => {
  // Equal entries keep their order: a later timer that ends sooner does not jump ahead.
  const ties = [
    item('d01', 'timers', 'timer', 'paused', { remaining: '0:09:00' }),
    item('d02', 'timers', 'input_boolean', 'on'),
    item('d03', 'timers', 'timer', 'active', { finishes_at: '2031-01-06T12:30:00' }),
    item('d04', 'timers', 'input_boolean', 'on'),
    item('d05', 'timers', 'timer', 'active', { finishes_at: '2031-01-06T12:01:00' }),
  ]
  assert.deepEqual(shown(planCard(ties, 40, 36)), ['d02', 'd04', 'd01', 'd03', 'd05'])
  // The order does not come from the key, the label or the position: reversed input gives reversed ties.
  assert.deepEqual(shown(planCard(ties.toReversed(), 40, 36)), ['d04', 'd02', 'd05', 'd03', 'd01'])
  const renamed = ties.map((each, index) => ({ ...each, key: `z${9 - index}`, label: `Made-up ${index}` }))
  assert.deepEqual(shown(planCard(renamed, 40, 36)), ['z8', 'z6', 'z9', 'z7', 'z5'])

  // A kind the card has no rule for is kept, after the primary rows, in place among the helpers.
  const odd = [item('e01', 'climate', 'made_up_kind', 'made_up'), item('e02', 'climate', 'sensor', '5'), item('e03', 'climate', 'climate', 'off')]
  assert.deepEqual(shown(planCard(odd, 40, 22)), ['e03', 'e01', 'e02'])
  // A rule belongs to its own group: the same kinds elsewhere stay in the order they came.
  for (const name of HOME_GROUP_IDS.filter((id) => !['climate', 'garage', 'locks', 'timers'].includes(id))) {
    const mixed = [
      item('f01', name, 'binary_sensor', 'on'),
      item('f02', name, 'input_boolean', 'on'),
      item('f03', name, 'timer', 'active'),
      item('f04', name, 'lock', 'locked'),
      item('f05', name, 'input_text', 'Made-up text'),
      item('f06', name, 'climate', 'heat'),
    ]
    assert.deepEqual(shown(planCard(mixed, 40, 22)), ['f01', 'f02', 'f03', 'f04', 'f05', 'f06'], name)
  }
  // A lock in the climate group, or a thermostat among the timers, is a helper there.
  assert.deepEqual(shown(planCard([item('g01', 'climate', 'lock', 'locked'), item('g02', 'climate', 'climate', 'heat')], 40, 22)), ['g02', 'g01'])
  assert.deepEqual(shown(planCard([item('g01', 'timers', 'climate', 'heat'), item('g02', 'timers', 'timer', 'idle')], 40, 22)), ['g02', 'g01'])

  // The entries handed in are read, never sorted or changed: frozen input plans without error.
  const frozen = Object.freeze(ties.map((each) => Object.freeze({ ...each, attributes: Object.freeze({ ...each.attributes }) })))
  const before = JSON.stringify(frozen)
  const planned = planCard(frozen, 3, 36)
  assert.equal(JSON.stringify(frozen), before)
  assert.deepEqual(frozen.map((each) => each.key), ['d01', 'd02', 'd03', 'd04', 'd05'])
  // The rows are the same entry objects, not copies.
  assert.equal(planned.rows[0].entry, frozen[1])
})

test('a held Home model plans the same card, and the detail sheet keeps every entry in key order', () => {
  const model = {
    k01_made_up: { label: 'Made-up one', group: 'climate', kind: 'sensor', state: '40', attributes: { unit_of_measurement: '%' } },
    k02_made_up: { label: 'Made-up two', group: 'climate', kind: 'sensor', state: 'unavailable', attributes: {} },
    k03_made_up: { label: 'Made-up three', group: 'climate', kind: 'climate', state: 'heat', attributes: { current_temperature: 67, temperature: 69 } },
    k04_made_up: { label: 'Made-up four', group: 'climate', kind: 'binary_sensor', state: null, attributes: {} },
    k05_made_up: { label: 'Made-up five', group: 'climate', kind: 'climate', state: 'unknown', attributes: {} },
  }
  const cache: EntryCache = new WeakMap()
  const view = readView('home', model, cache)
  const plan = planCard(view.byGroup.climate, PLACE.climate, 22)
  assert.deepEqual([shown(plan), plan.hidden], [['k03_made_up', 'k05_made_up'], 3])
  assert.equal(describe(plan.rows[1].entry, NOW).value, 'Unknown')
  // The group behind the card is untouched: five entries, key order, none skipped.
  assert.deepEqual(view.byGroup.climate.map((each) => each.key), Object.keys(model))
  assert.deepEqual([view.entries.length, view.skipped], [5, 0])
  // While the link is down the session holds the same model. Reading it again gives the same card.
  const again = readView('home', model, cache)
  assert.deepEqual(planCard(again.byGroup.climate, PLACE.climate, 22), plan)
  // A room's climate bank is not a Home card and keeps key order.
  const room = readView('rooms/shed', model, new WeakMap())
  assert.deepEqual(room.byGroup.climate.map((each) => each.key), Object.keys(model))
})

test('climate shows current and target at a glance', () => {
  const climate = describe(entry({ kind: 'climate', state: 'heat', attributes: { current_temperature: 68.4, temperature: 70, hvac_action: 'heating' } }), NOW)
  assert.equal(climate.value, '68.4°')
  assert.equal(climate.glance, '68.4° → 70°')
  assert.equal(climate.detail, 'Heating to 70°')
  assert.equal(describe(entry({ kind: 'climate', state: 'off', attributes: { current_temperature: 68 } }), NOW).glance, '68° · Off')
  assert.equal(describe(entry({ kind: 'climate', state: 'heat', attributes: { current_temperature: 68 } }), NOW).glance, undefined)
  assert.equal(describe(entry({ kind: 'climate', state: 'unavailable' }), NOW).value, 'Unavailable')
})

// Automatic modes report a low and a high target (OP1218). Every number below is made up.
test('climate in an automatic mode shows both reported targets, and never a made-up range', () => {
  const climate = (state: string | null, attributes: Entry['attributes'] = {}) => describe(entry({ kind: 'climate', state, attributes }), NOW)
  const pair = { current_temperature: 68, target_temp_low: 64, target_temp_high: 74 }
  for (const state of ['heat_cool', 'auto']) {
    assert.deepEqual(
      climate(state, { ...pair, hvac_action: 'idle', current_humidity: 41 }),
      { title: 'Test item', value: '68°', glance: '68° → 64°–74°', detail: 'Idle to 64°–74° · 41% humidity', tone: 'on' },
      state,
    )
  }
  // Text numbers and tenths read as they do for a single target, and equal targets are still in order.
  const text = climate('auto', { current_temperature: '68.44', target_temp_low: '63.96', target_temp_high: ' 74.25 ' })
  assert.deepEqual([text.glance, text.detail], ['68.4° → 64°–74.3°', 'Auto to 64°–74.3°'])
  assert.equal(climate('heat_cool', { ...pair, target_temp_low: -2, target_temp_high: -2 }).glance, '68° → -2°–-2°')
  // A missing current temperature leaves the reported pair visible.
  const blind = climate('heat_cool', { target_temp_low: 64, target_temp_high: 74 })
  assert.deepEqual([blind.value, blind.glance, blind.detail], ['Heat cool', '64°–74°', 'Heat cool to 64°–74°'])

  // A valid single target is shown as before, with or without a pair beside it.
  const single = climate('heat_cool', { ...pair, temperature: 70, hvac_action: 'cooling' })
  assert.deepEqual([single.glance, single.detail], ['68° → 70°', 'Cooling to 70°'])
  // A single target that is not a number does not hide the pair.
  assert.equal(climate('auto', { ...pair, temperature: 'unknown' }).glance, '68° → 64°–74°')

  // A pair that is inverted, partial, empty, a yes or no, or not a number is never shown as a range.
  const bad: Entry['attributes'][] = [
    { target_temp_low: 74, target_temp_high: 64 },
    { target_temp_low: 64 },
    { target_temp_high: 74 },
    { target_temp_low: '', target_temp_high: 74 },
    { target_temp_low: 64, target_temp_high: '  ' },
    { target_temp_low: true, target_temp_high: 74 },
    { target_temp_low: 64, target_temp_high: false },
    ...['0x40', '0b1000000', '0o100'].map(target_temp_low => ({ target_temp_low, target_temp_high: 74 })),
    { target_temp_low: 64, target_temp_high: '1e308' },
    { target_temp_low: 'unknown', target_temp_high: 74 },
    { target_temp_low: 64, target_temp_high: 'unavailable' },
    { target_temp_low: 64, target_temp_high: '74°' },
    { target_temp_low: null as unknown as number, target_temp_high: 74 },
    { target_temp_low: NaN, target_temp_high: 74 },
    { target_temp_low: -Infinity, target_temp_high: 74 },
    { target_temp_low: 64, target_temp_high: Infinity },
    { target_temp_low: [64] as unknown as number, target_temp_high: 74 },
  ]
  for (const targets of bad) {
    for (const state of ['heat_cool', 'auto']) {
      const reading = climate(state, { current_temperature: 68, hvac_action: 'idle', current_humidity: 41, ...targets })
      const note = `${state} ${JSON.stringify(targets)}`
      assert.equal(reading.value, '68°', note)
      assert.equal(reading.glance, undefined, note)
      assert.equal(reading.detail, 'Idle · 41% humidity', note)
    }
  }

  // Only the automatic modes read the pair. Off, unavailable and unknown stay as they were.
  for (const state of ['heat', 'cool', 'dry', 'fan_only', 'made_up']) {
    const reading = climate(state, pair)
    assert.equal(reading.glance, undefined, state)
    assert.doesNotMatch(reading.detail, /64|74/, state)
  }
  assert.deepEqual(climate('off', { ...pair, current_humidity: 41 }), { title: 'Test item', value: '68°', glance: '68° · Off', detail: 'Off · 41% humidity', tone: 'idle' })
  for (const [state, value] of [['unavailable', 'Unavailable'], ['unknown', 'Unknown'], [null, 'Unavailable']] as const) {
    assert.deepEqual(climate(state, pair), { title: 'Test item', value, detail: '', tone: 'na' }, String(state))
  }
})

test('calendar shows its title and time at a glance, media its title', () => {
  const event = describe(entry({ kind: 'calendar', state: 'off', attributes: { message: 'Made-up event', start_time: '2031-01-06 15:30:00' } }), NOW)
  assert.equal(event.title, 'Made-up event')
  assert.match(event.value, /3:30/)
  const playing = describe(entry({ kind: 'media_player', state: 'playing', attributes: { media_title: 'Made-up title' } }), NOW)
  assert.deepEqual([playing.title, playing.value], ['Made-up title', 'Playing'])
  assert.equal(describe(entry({ kind: 'media_player', state: null }), NOW).value, 'Unavailable')
})

// Room header status

function texts(entries: Entry[]): Record<string, string> {
  return Object.fromEntries(roomGlance(entries).map((item) => [item.id, item.text]))
}

test('the room header counts lights by their explicit state and names the ones it cannot read', () => {
  const light = (key: string, state: string | null): Entry => entry({ key, state })
  assert.deepEqual(roomGlance([light('a', 'on'), light('b', 'off'), light('c', 'on')]), [
    { id: 'lights', text: '2 of 3 lights on', tone: 'on' },
  ])
  assert.deepEqual(roomGlance([light('a', 'off'), light('b', 'off')]), [{ id: 'lights', text: '0 of 2 lights on', tone: 'idle' }])
  assert.deepEqual(roomGlance([light('a', 'on')]), [{ id: 'lights', text: '1 of 1 light on', tone: 'on' }])
  // Missing, unavailable, unknown and unrecognised states are never counted as off.
  assert.deepEqual(roomGlance([light('a', 'on'), light('b', null), light('c', 'unavailable'), light('d', 'unknown'), light('e', 'ON')]), [
    { id: 'lights', text: '1 of 5 lights on, 4 unknown', tone: 'on' },
  ])
  assert.deepEqual(roomGlance([light('a', 'off'), light('b', 'unavailable')]), [
    { id: 'lights', text: '0 of 2 lights on, 1 unknown', tone: 'na' },
  ])
  assert.deepEqual(roomGlance([light('a', null), light('b', 'unknown')]), [{ id: 'lights', text: '2 lights unknown', tone: 'na' }])
})

test('the room header reads illuminance only from a sensor typed as illuminance', () => {
  const lux = (key: string, state: string | null, attributes: Entry['attributes'] = { device_class: 'illuminance', unit_of_measurement: 'lx' }): Entry =>
    entry({ key, group: 'sensors', kind: 'sensor', state, attributes })
  assert.deepEqual(roomGlance([lux('a', '120.44')]), [{ id: 'illuminance', text: 'Illuminance 120.4 lx', tone: 'idle' }])
  assert.equal(texts([lux('a', '80'), lux('b', '340')]).illuminance, 'Illuminance 80–340 lx')
  assert.equal(texts([lux('a', '80'), lux('b', '80')]).illuminance, 'Illuminance 80 lx')
  assert.equal(texts([lux('a', '80'), lux('b', 'unavailable')]).illuminance, 'Illuminance 80 lx, 1 unknown')
  assert.equal(texts([lux('a', '12', { device_class: 'illuminance' })]).illuminance, 'Illuminance 12')
  // Different units are not put on one scale.
  assert.equal(
    texts([lux('a', '80'), lux('b', '3', { device_class: 'illuminance', unit_of_measurement: 'klx' })]).illuminance,
    'Illuminance 2 readings',
  )
  // A value that is not a plain reading is unknown, never zero.
  for (const state of [null, 'unknown', 'unavailable', '', 'bright', 'NaN', 'Infinity', '-5']) {
    assert.deepEqual(roomGlance([lux('a', state)]), [{ id: 'illuminance', text: 'Illuminance unknown', tone: 'na' }], String(state))
  }
  // Nothing is inferred from a label, a key, a group or another type of sensor.
  assert.deepEqual(roomGlance([lux('illuminance', '50', { device_class: 'temperature', unit_of_measurement: 'lx' })]), [])
  assert.deepEqual(roomGlance([lux('lux', '50', { unit_of_measurement: 'lx' })]), [])
  assert.deepEqual(roomGlance([entry({ key: 'a', label: 'Illuminance', kind: 'input_number', state: '50', attributes: { device_class: 'illuminance' } })]), [])
})

test('the room header reads temperature and humidity only from sensors with a matching class and unit', () => {
  const sensor = (deviceClass: string, unit: string | undefined) => (key: string, state: string | null, attributes: Entry['attributes'] = {}): Entry =>
    entry({ key, group: 'sensors', kind: 'sensor', state, attributes: { device_class: deviceClass, ...(unit === undefined ? {} : { unit_of_measurement: unit }), ...attributes } })
  const warm = sensor('temperature', '°F')
  // The connected gateway strips all attributes on loss. Keep the row, never guess its type.
  const absent = readView('rooms/kitchen-dining', {
    item_001: { label: 'Temperature', kind: 'sensor', group: 'sensors', state: null, attributes: {} },
  })
  assert.equal(absent.entries.length, 1)
  assert.deepEqual(roomGlance(absent.entries), [])
  const metric = sensor('temperature', '°C')
  const damp = sensor('humidity', '%')
  assert.deepEqual(roomGlance([warm('a', '70.46')]), [{ id: 'temperature', text: 'Temp 70.5°F', tone: 'idle' }])
  assert.deepEqual(roomGlance([damp('a', '44.96')]), [{ id: 'humidity', text: 'Humidity 45%', tone: 'idle' }])
  assert.equal(texts([warm('a', '68'), warm('b', '72.5')]).temperature, 'Temp 68–72.5°F')
  assert.equal(texts([metric('a', '21'), metric('b', '21')]).temperature, 'Temp 21°C')
  assert.equal(texts([metric('a', '-5.5'), metric('b', 'unavailable')]).temperature, 'Temp -5.5°C, 1 unknown')
  assert.equal(texts([damp('a', '40'), damp('b', '55'), damp('c', null)]).humidity, 'Humidity 40–55%, 1 unknown')
  assert.equal(texts([warm('a', '70', { unit_of_measurement: ' °F ' })]).temperature, 'Temp 70°F')
  // Fahrenheit and Celsius are counted, never converted or put on one scale.
  assert.equal(texts([warm('a', '70'), metric('b', '21')]).temperature, 'Temp 2 readings')
  assert.equal(texts([warm('a', '70'), metric('b', '21'), metric('c', 'unknown')]).temperature, 'Temp 2 readings, 1 unknown')
  // A value that is not a plain reading, or is outside what its unit can plausibly be, is unknown, never zero.
  for (const state of [null, 'unknown', 'unavailable', '', 'warm', '0x20', '0b1', '0O33', 'NaN', 'Infinity', '-Infinity', '-77', '213', '1e9']) {
    assert.deepEqual(roomGlance([warm('a', state)]), [{ id: 'temperature', text: 'Temp unknown', tone: 'na' }], String(state))
  }
  for (const state of ['-61', '-127', '101', '150']) {
    assert.deepEqual(roomGlance([metric('a', state)]), [{ id: 'temperature', text: 'Temp unknown', tone: 'na' }], state)
  }
  for (const state of [null, 'unavailable', '', 'humid', '0x20', '0b1', 'NaN', '-0.1', '100.1', '255']) {
    assert.deepEqual(roomGlance([damp('a', state)]), [{ id: 'humidity', text: 'Humidity unknown', tone: 'na' }], String(state))
  }
  // Each unit has its own span, and the ends of a span are readings.
  assert.equal(texts([warm('a', '150')]).temperature, 'Temp 150°F')
  assert.equal(texts([warm('a', '-76'), warm('b', '212')]).temperature, 'Temp -76–212°F')
  assert.equal(texts([metric('a', '-60'), metric('b', '100')]).temperature, 'Temp -60–100°C')
  assert.equal(texts([damp('a', '0'), damp('b', '100')]).humidity, 'Humidity 0–100%')
  // A sensor of the type in another unit, or none, adds no part: its unit is not guessed.
  for (const unit of ['', 'K', '°', 'F', 'C', '°f', 'degF', '%', 'lx', 'constructor', '__proto__', 7, true]) {
    assert.deepEqual(roomGlance([warm('a', '70', { unit_of_measurement: unit }), sensor('temperature', undefined)('b', '70')]), [], String(unit))
  }
  for (const unit of ['', '%RH', 'g/m³', '°F', 'percent', 'toString', 0.5]) {
    assert.deepEqual(roomGlance([damp('a', '45', { unit_of_measurement: unit }), sensor('humidity', undefined)('b', '45')]), [], String(unit))
  }
  // Nothing is inferred from a label, a key, a group, a unit alone or another type of entry.
  assert.deepEqual(roomGlance([entry({ key: 'temperature', label: 'Temperature', group: 'sensors', kind: 'sensor', state: '70', attributes: { unit_of_measurement: '°F' } })]), [])
  assert.deepEqual(roomGlance([entry({ key: 'humidity', label: 'Humidity', group: 'sensors', kind: 'sensor', state: '45', attributes: { unit_of_measurement: '%' } })]), [])
  assert.deepEqual(roomGlance([sensor('Temperature', '°F')('a', '70'), sensor('moisture', '%')('b', '45'), sensor('battery', '%')('c', '45')]), [])
  for (const kind of ['climate', 'weather', 'input_number', 'binary_sensor']) {
    assert.deepEqual(roomGlance([{ ...warm('a', '70', { current_temperature: 70, temperature: 70 }), kind }, { ...damp('b', '45', { current_humidity: 45, humidity: 45 }), kind }]), [], kind)
  }
  // The parts stand after illuminance and before covers, whatever order the entries come in.
  const room = [damp('h', '45'), entry({ key: 'c', group: 'covers', kind: 'cover', state: 'closed' }), warm('t', '70'), sensor('illuminance', 'lx')('i', '210'), entry({ key: 'l', state: 'on' })]
  const expected = [
    { id: 'lights', text: '1 of 1 light on', tone: 'on' },
    { id: 'illuminance', text: 'Illuminance 210 lx', tone: 'idle' },
    { id: 'temperature', text: 'Temp 70°F', tone: 'idle' },
    { id: 'humidity', text: 'Humidity 45%', tone: 'idle' },
    { id: 'covers', text: '0 of 1 cover open', tone: 'idle' },
  ]
  const frozen = JSON.stringify(room)
  assert.deepEqual(roomGlance(room), expected)
  assert.deepEqual(roomGlance([...room].reverse()), expected)
  assert.equal(JSON.stringify(room), frozen)
  for (const item of roomGlance([...Array.from({ length: 120 }, (_, index) => warm(`t${index}`, index % 2 ? '-75.94' : 'unavailable')), damp('h', '99.94'), damp('g', '0.06')])) {
    assert.ok(item.text.length <= 32, item.text)
    assert.doesNotMatch(item.text, /\b(now|live|current|fresh|stale|all clear|ok)\b/i)
  }
})

test('the room header gives covers their state and a position only when every open one sent it', () => {
  const cover = (key: string, state: string | null, position?: Entry['attributes'][string]): Entry =>
    entry({ key, group: 'covers', kind: 'cover', state, attributes: position === undefined ? {} : { current_position: position } })
  assert.deepEqual(roomGlance([cover('a', 'open', 40)]), [{ id: 'covers', text: '1 of 1 cover open at 40%', tone: 'on' }])
  assert.equal(texts([cover('a', 'open', 40), cover('b', 'open', 100), cover('c', 'closed', 0)]).covers, '2 of 3 covers open at 40–100%')
  assert.equal(texts([cover('a', 'open', 40), cover('b', 'open')]).covers, '2 of 2 covers open')
  assert.deepEqual(roomGlance([cover('a', 'closed', 0), cover('b', 'closed')]), [{ id: 'covers', text: '0 of 2 covers open', tone: 'idle' }])
  assert.equal(texts([cover('a', 'opening', 10), cover('b', 'closing'), cover('c', 'closed')]).covers, '0 of 3 covers open, 2 moving')
  assert.deepEqual(roomGlance([cover('a', 'closed'), cover('b', 'unavailable'), cover('c', 'stopped')]), [
    { id: 'covers', text: '0 of 3 covers open, 2 unknown', tone: 'na' },
  ])
  assert.deepEqual(roomGlance([cover('a', null), cover('b', 'unknown')]), [{ id: 'covers', text: '2 covers unknown', tone: 'na' }])
  // A position outside 0 to 100, or not a number, is left out.
  for (const position of [-1, 101, 'half', true, '']) {
    assert.equal(texts([cover('a', 'open', position)]).covers, '1 of 1 cover open', String(position))
  }
})

test('the room header names what is playing, and stays silent about a player that is explicitly not playing', () => {
  const player = (key: string, state: string | null, attributes: Entry['attributes'] = {}, label = 'Test speaker'): Entry =>
    entry({ key, label, group: 'media', kind: 'media_player', state, attributes })
  assert.deepEqual(roomGlance([player('a', 'playing', { media_title: 'Made-up Song' })]), [
    { id: 'media', text: 'Playing Made-up Song', tone: 'on' },
  ])
  assert.equal(texts([player('a', 'playing')]).media, 'Playing on Test speaker')
  for (const title of ['', '   ', 7, true]) {
    assert.equal(texts([player('a', 'playing', { media_title: title })]).media, 'Playing on Test speaker', String(title))
  }
  assert.equal(texts([player('a', 'playing', { media_title: 'One' }), player('b', 'playing', { media_title: 'Two' })]).media, '2 playing')
  for (const state of ['off', 'idle', 'paused', 'standby', 'on', 'buffering']) {
    assert.deepEqual(roomGlance([player('a', state, { media_title: 'Made-up Song' })]), [], state)
  }
  assert.deepEqual(roomGlance([player('a', 'idle'), player('b', 'unavailable'), player('c', null)]), [
    { id: 'media', text: 'Media 2 unknown', tone: 'na' },
  ])
  assert.equal(texts([player('a', 'playing', { media_title: 'One' }), player('b', 'unknown')]).media, 'Playing One, 1 unknown')
})

test('the room header status is bounded: long and odd text is cut, and what is unknown is never cut away', () => {
  const long = 'Very long made-up title '.repeat(20)
  const items = roomGlance([
    entry({ key: 'a', group: 'media', kind: 'media_player', state: 'playing', attributes: { media_title: `  ${long}\n\twith\u0000 breaks ` } }),
    entry({ key: 'b', group: 'media', kind: 'media_player', state: 'unavailable' }),
    entry({ key: 'c', group: 'sensors', kind: 'sensor', state: '5', attributes: { device_class: 'illuminance', unit_of_measurement: 'x'.repeat(200) } }),
    entry({ key: 'd', label: 'L'.repeat(120), group: 'media', kind: 'media_player', state: 'off' }),
  ])
  assert.deepEqual(items.map((item) => item.id), ['illuminance', 'media'])
  for (const item of items) {
    assert.ok(item.text.length <= 64, item.text)
    assert.doesNotMatch(item.text, /\p{Cc}|\s{2}/u, item.text)
  }
  assert.match(items[1].text, /^Playing Very long made-up title .*…, 1 unknown$/)
  assert.match(items[0].text, /^Illuminance 5 x+…$/)
  const named = roomGlance([entry({ key: 'a', label: 'L'.repeat(120), group: 'media', kind: 'media_player', state: 'playing' })])
  assert.ok(named[0].text.length <= 64 && named[0].text.endsWith('…'), named[0].text)
})

test('the room header status covers only what the room reports, in one fixed order, and claims nothing else', () => {
  assert.deepEqual(roomGlance([]), [])
  // Partial coverage: kinds the header does not sum up add no line, and no all-clear is made for them.
  const others = ['switch', 'binary_sensor', 'lock', 'climate', 'fan', 'scene', 'sensor', 'camera', 'weather'].map((kind, index) =>
    entry({ key: `other_${index}`, label: 'Lights on illuminance cover playing', group: 'sensors', kind, state: index % 2 ? 'on' : 'unavailable' }),
  )
  assert.deepEqual(roomGlance(others), [])
  const mixed: Entry[] = [
    entry({ key: 'm', group: 'media', kind: 'media_player', state: 'playing', attributes: { media_title: 'Made-up Song' } }),
    entry({ key: 'c', group: 'covers', kind: 'cover', state: 'open', attributes: { current_position: 55 } }),
    entry({ key: 's', group: 'sensors', kind: 'sensor', state: '210', attributes: { device_class: 'illuminance', unit_of_measurement: 'lx' } }),
    entry({ key: 'l2', state: 'unavailable' }),
    entry({ key: 'l1', state: 'on', attributes: { brightness: 128 } }),
    ...others,
  ]
  const frozen = JSON.stringify(mixed)
  const expected = [
    { id: 'lights', text: '1 of 2 lights on, 1 unknown', tone: 'on' },
    { id: 'illuminance', text: 'Illuminance 210 lx', tone: 'idle' },
    { id: 'covers', text: '1 of 1 cover open at 55%', tone: 'on' },
    { id: 'media', text: 'Playing Made-up Song', tone: 'on' },
  ]
  assert.deepEqual(roomGlance(mixed), expected)
  assert.deepEqual(roomGlance([...mixed].reverse()), expected)
  assert.deepEqual(roomGlance(mixed), expected)
  assert.equal(JSON.stringify(mixed), frozen)
  // The words say what was reported. Whether it is current is the header notice's to say.
  for (const item of roomGlance(mixed)) assert.doesNotMatch(item.text, /\b(now|live|current|fresh|stale|all clear|ok)\b/i)
})

test('the room view keeps its title and total, puts the status between them and counts visible items', () => {
  const room = readFileSync(join(import.meta.dirname, '..', 'src', 'views', 'Room.svelte'), 'utf8')
  const head = room.slice(room.indexOf('roomhead'), room.indexOf('data-testid="room-scroll"'))
  const order = ['aria-label="Close room"', '{$route.label}</h1>', 'data-testid="room-status"', 'data-testid="room-count"'].map((part) => head.indexOf(part))
  assert.ok(order.every((at, index) => at >= 0 && (index === 0 || at > order[index - 1])), String(order))
  assert.match(head, /rows\.length === 1/)
  assert.match(room, /roomGlance\(facts\)/)
  assert.match(room, /roomSections\(sections, preference\)/)
  assert.match(room, /<RoomBank \{section\}/)
})

// The production client holds no stand-in data source

test('nothing under src is a fixture, demo or sample, and only the gated binding submits an action', () => {
  const root = join(import.meta.dirname, '..', 'src')
  const files = readdirSync(root, { recursive: true, withFileTypes: true }).filter((file) => file.isFile())
  const grantedCalls: string[] = []
  assert.ok(files.length > 10)
  for (const file of files) {
    const path = join(file.parentPath, file.name)
    const text = readFileSync(path, 'utf8')
    assert.doesNotMatch(file.name, /fixture|demo|sample|mock/i, path)
    assert.doesNotMatch(text, /createFixtureGateway|fixture-gateway|VITE_PANEL_TRANSPORT|lamp\.set|\bdemo\b|sample data/i, path)
    // Generic command API stays in the isolated harness. Only the view binding
    // calls the connected session's grant-checked sender.
    if (!path.endsWith(join('core', 'commands.ts'))) assert.doesNotMatch(text, /\.command\(/, path)
    grantedCalls.push(...Array.from(text.matchAll(/\.sendGranted\s*\(/g), () => path))
    // Same origin only: no address is written into the client.
    assert.doesNotMatch(text, /https?:\/\/|wss?:\/\//, path)
  }
  assert.deepEqual(grantedCalls, [join(root, 'shell', 'control-store.ts')])
})

test('room ranges compare full units before shortening their visible labels', () => {
  const meters = ['abcdefghijk-A', 'abcdefghijk-B'].map((unit, index) => entry({
    kind: 'sensor', state: String(10 + index), attributes: { device_class: 'illuminance', unit_of_measurement: unit },
  }))
  assert.equal(texts(meters).illuminance, 'Illuminance 2 readings')
})

test('room titles stop at a Unicode character boundary', () => {
  const player = entry({ kind: 'media_player', state: 'playing', attributes: { media_title: 'a'.repeat(30) + '🎼xx' } })
  assert.equal(texts([player]).media, 'Playing ' + 'a'.repeat(30) + '🎼…')
})

test('room summaries keep finite readings and handle an empty media label', () => {
  const player = entry({ kind: 'media_player', state: 'playing', label: '   ' })
  const lux = entry({ kind: 'sensor', state: '1e308', attributes: { device_class: 'illuminance', unit_of_measurement: 'lx' } })
  assert.equal(texts([lux]).illuminance, 'Illuminance 1e+308 lx')
  assert.equal(texts([player]).media, 'Playing')
})
