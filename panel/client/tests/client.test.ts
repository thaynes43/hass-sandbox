import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { EVERYDAY_LAYOUT, swapSlots } from '../src/core/layout.ts'
import { ROOMS, ROUTES } from '../src/core/router.ts'
import { DENIED_CLOSE_CODES, PanelSession } from '../src/core/session.ts'
import { planCard } from '../src/core/card.ts'
import { bannerText, paneKind, paneText, showsReadings, staleNotice } from '../src/core/status.ts'
import {
  HOME_GROUP_IDS,
  ROOM_GROUPS,
  attributeRows,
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
  assert.equal(describe(entry({ kind: 'calendar', state: 'off' }), NOW).value, 'Nothing soon')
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

test('Home groups are the sixteen stable IDs: thirteen movable, and timers, lunch and schedule fixed', () => {
  const movable = EVERYDAY_LAYOUT.slots.map((slot) => slot.id)
  const fixed = EVERYDAY_LAYOUT.fixed.map((slot) => slot.id)
  assert.deepEqual(fixed, ['timers', 'lunch', 'schedule'])
  assert.equal(movable.length, 13)
  assert.deepEqual([...movable, ...fixed].sort(), [...HOME_GROUP_IDS].sort())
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
  // Unavailable is said outright, never left as a blank text.
  for (const state of [null, 'unavailable']) {
    assert.deepEqual(describe(entry({ group: 'lunch', kind: 'sensor', state }), NOW), { title: 'Test item', value: 'Unavailable', detail: '', tone: 'na' })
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
  assert.deepEqual(planCard([note('a')], 7, false, 36), { lead: null, rows: [{ entry: note('a'), lines: 7, dense: false }], hidden: 0, tall: false })
  const long = note('a', 'x'.repeat(200))
  assert.deepEqual(planCard([long], 2, false, 36).rows, [{ entry: long, lines: 2, dense: true }])
  assert.deepEqual(planCard([long], 7, false, 22).rows, [{ entry: long, lines: 9, dense: true }])
  // Several share the rows, and none is dropped while there is a row each.
  assert.deepEqual(planCard([note('a'), note('b')], 4, false, 22).rows.map((row) => row.lines), [2, 2])
  assert.deepEqual(planCard([note('a'), note('b'), note('c')], 4, false, 22).rows.map((row) => row.lines), [1, 1, 1])
  const crowded = planCard([note('a'), note('b'), note('c')], 2, false, 22)
  assert.deepEqual([crowded.rows.length, crowded.hidden], [1, 2])
  // In the large place a text is the lead, with more lines when nothing sits under it.
  assert.equal(planCard([note('a')], 3, true, 46).lead?.lines, 6)
  const led = planCard([note('a'), note('b'), note('c'), note('d')], 3, true, 46)
  assert.deepEqual([led.lead?.lines, led.rows.length, led.hidden], [4, 1, 2])
  // An unavailable text still has its row.
  assert.equal(planCard([note('a', null)], 2, false, 36).rows.length, 1)

  // Readings: two lines each while rows allow, one line when they do not, and a count when they overflow.
  assert.equal(planCard([plain('a'), plain('b')], 4, false, 22).tall, true)
  assert.equal(planCard([plain('a'), plain('b'), plain('c')], 4, false, 22).tall, false)
  const full = planCard([plain('a'), plain('b'), plain('c'), plain('d'), plain('e')], 4, false, 22)
  assert.deepEqual([full.rows.length, full.hidden, full.tall], [3, 2, false])
  assert.deepEqual(planCard([], 4, false, 22), { lead: null, rows: [], hidden: 0, tall: false })
  // A reading in the large place keeps its large value and the rows below it.
  const hero = planCard([plain('a'), plain('b')], 3, true, 46)
  assert.deepEqual([hero.lead?.entry.key, hero.rows.length, hero.tall], ['a', 1, true])
})

test('climate shows current and target at a glance, calendar its title and time, media its title', () => {
  const climate = describe(entry({ kind: 'climate', state: 'heat', attributes: { current_temperature: 68.4, temperature: 70, hvac_action: 'heating' } }), NOW)
  assert.equal(climate.value, '68.4°')
  assert.equal(climate.glance, '68.4° → 70°')
  assert.equal(climate.detail, 'Heating to 70°')
  assert.equal(describe(entry({ kind: 'climate', state: 'off', attributes: { current_temperature: 68 } }), NOW).glance, '68° · Off')
  assert.equal(describe(entry({ kind: 'climate', state: 'heat', attributes: { current_temperature: 68 } }), NOW).glance, undefined)
  assert.equal(describe(entry({ kind: 'climate', state: 'unavailable' }), NOW).value, 'Unavailable')

  const event = describe(entry({ kind: 'calendar', state: 'off', attributes: { message: 'Made-up event', start_time: '2031-01-06 15:30:00' } }), NOW)
  assert.equal(event.title, 'Made-up event')
  assert.match(event.value, /3:30/)
  const playing = describe(entry({ kind: 'media_player', state: 'playing', attributes: { media_title: 'Made-up title' } }), NOW)
  assert.deepEqual([playing.title, playing.value], ['Made-up title', 'Playing'])
  assert.equal(describe(entry({ kind: 'media_player', state: null }), NOW).value, 'Unavailable')
})

// The production client holds no stand-in data source

test('nothing under src is a fixture, demo or sample, and the client sends no command', () => {
  const root = join(import.meta.dirname, '..', 'src')
  const files = readdirSync(root, { recursive: true, withFileTypes: true }).filter((file) => file.isFile())
  assert.ok(files.length > 10)
  for (const file of files) {
    const path = join(file.parentPath, file.name)
    const text = readFileSync(path, 'utf8')
    assert.doesNotMatch(file.name, /fixture|demo|sample|mock/i, path)
    assert.doesNotMatch(text, /createFixtureGateway|fixture-gateway|VITE_PANEL_TRANSPORT|lamp\.set|\bdemo\b|sample data/i, path)
    // The session keeps its command API for a later story. No view or wiring calls it.
    if (!path.endsWith(join('core', 'session.ts'))) assert.doesNotMatch(text, /\.command\(/, path)
    // Same origin only: no address is written into the client.
    assert.doesNotMatch(text, /https?:\/\/|wss?:\/\//, path)
  }
})
