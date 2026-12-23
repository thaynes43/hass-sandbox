import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { cardOrder, planCard } from '../src/core/card.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { HOME_GROUP_IDS, ROOM_GROUPS, describe, parseEntry, readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { assertFactCard, factCard, facts } from './fact-card-source.ts'

// The filter a photo frame has on display (OP1255). Every name, key and label below is made up for the test.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
const HOME = new Set(HOME_GROUP_IDS)
const ROOM = new Set(ROOM_GROUPS.map(([id]) => id))
const NAME = 'Made-up Summer & Lake 2031'

function raw(patch: Record<string, unknown> = {}): Record<string, unknown> {
  return { label: 'Made-up frame', group: 'photos', kind: 'sensor', state: 'playing', attributes: {}, photoFilter: NAME, ...patch }
}

function frame(patch: Record<string, unknown> = {}, key = 'frame_001'): Entry {
  const parsed = parseEntry(key, raw(patch), HOME)
  assert.ok(parsed)
  return parsed
}

const named = (value: unknown, patch: Record<string, unknown> = {}): string | undefined => frame({ ...patch, photoFilter: value }).photoFilter

test('the filter name is read only from a playing or paused photos sensor', () => {
  assert.deepEqual(frame(), { key: 'frame_001', label: 'Made-up frame', group: 'photos', kind: 'sensor', state: 'playing', attributes: {}, photoFilter: NAME })
  assert.equal(frame({ state: 'paused' }).photoFilter, NAME)
  // Any other state, kind or group keeps the entry and reads no name.
  for (const state of [null, 'unavailable', 'unknown', 'idle', 'off', 'on', 'Playing', 'playing ', 'stopped', '']) {
    const other = frame({ state })
    assert.equal('photoFilter' in other, false, String(state))
    assert.equal(other.state, state)
  }
  for (const kind of ['media_player', 'binary_sensor', 'input_text', 'camera', 'Sensor']) {
    assert.equal('photoFilter' in frame({ kind }), false, kind)
  }
  for (const group of ['movies', 'cameras', 'music', 'health']) {
    assert.equal('photoFilter' in frame({ group }), false, group)
  }
  // A room has no photos group, so the entry itself is not accepted there.
  assert.equal(parseEntry('frame_001', raw(), ROOM), null)
  // Only the top-level field is read: a name inside the attributes is not a filter, and is not kept at all.
  const nested = frame({ photoFilter: undefined, attributes: { photoFilter: NAME, photo_filter: NAME, filter: NAME } })
  assert.equal('photoFilter' in nested, false)
  assert.deepEqual(nested.attributes, {})
  // No other spelling of the field is read.
  for (const field of ['photo_filter', 'filter', 'photofilter', 'PhotoFilter', 'displaying_filter_name']) {
    assert.equal('photoFilter' in frame({ photoFilter: undefined, [field]: NAME }), false, field)
  }
})

test('the filter name is kept as sent, up to 80 UTF-16 units', () => {
  for (const name of ['A', 'a'.repeat(80), 'Été à la mer', '夏の思い出', 'Kids 👨‍👩‍👧 2031', "Nana's 80th", 'Tom & Jerry', 'Best of 2031: July', 'No. 5', 'Vol. 2', 'Sea & Sky', 'Road (B&W)', '100%', 'Made-up (wide) [set] #3', '  Padded  ']) {
    assert.equal(named(name), name, name)
  }
  // The limit counts UTF-16 units, so an astral letter is two.
  assert.equal(named('a'.repeat(81)), undefined)
  assert.equal(named('😀'.repeat(40)), '😀'.repeat(40))
  assert.equal(named(`a${'😀'.repeat(40)}`), undefined)
})

test('a name that is not plain display text is left out and the reading stays', () => {
  const refused: unknown[] = [
    // Not a text, or blank.
    undefined, null, 7, true, [NAME], { name: NAME }, '', ' ', '\u00a0', ' \u2003 ',
    '\u200d \u200c', '\ufe0f',
    // Controls, line breaks, direction overrides and broken letters.
    'Line\nbreak', 'Tab\there', 'Nul\u0000', 'Bell\u0007', 'Del\u007f', 'C1\u0085', 'Sep\u2028', 'Para\u2029', 'Flip\u202eped', 'Iso\u2066late', 'Half\ud83d', '\ude00Half',
    // Addresses.
    'https://example.invalid/album', 'HTTP://EXAMPLE.INVALID', 'see //example.invalid', 'www.example.invalid', 'example.invalid', 'made-up at mail.example.invalid', 'who@example.invalid',
    // Paths.
    '/made/up/folder', 'made/up', 'Made/Up', '../up', 'C:\\made\\up', 'made\\up', '~/made-up',
    // Ambiguous names also excluded by the gateway's identifier guard.
    'v1.2', 'e.g. lake', 'made_up lower case',
    // Entity IDs.
    'sensor.made_up_frame', 'media_player.made_up', 'input_text.made_up_1', 'Frame sensor.made_up_frame now', '(sensor.made_up_frame)', 'camera.made_up.jpg',
    // Markup.
    '<b>Made-up</b>', 'Made <up', 'Made > up', '&lt;Made-up&gt;', 'Made&#39;up', 'Made&#x27;up', 'Made&nbsp;up',
  ]
  for (const name of refused) {
    const entry = frame({ photoFilter: name })
    assert.equal('photoFilter' in entry, false, JSON.stringify(name))
    // The entry is still read, with the state it had.
    assert.deepEqual(entry, { key: 'frame_001', label: 'Made-up frame', group: 'photos', kind: 'sensor', state: 'playing', attributes: {} })
    assert.deepEqual(describe(entry, NOW), { title: 'Made-up frame', value: 'Playing', detail: '', tone: 'on' })
  }
})

test('the reading names the filter on display beside Playing or Paused, in the words sent', () => {
  assert.deepEqual(describe(frame(), NOW), { title: NAME, value: 'Playing', detail: 'Filter on display', tone: 'on' })
  assert.deepEqual(describe(frame({ state: 'paused' }), NOW), { title: NAME, value: 'Paused', detail: 'Filter on display', tone: 'idle' })
  // Nothing is trimmed, cut, cased or reworded.
  for (const name of ['made-up lower case', '  Padded  ', 'a'.repeat(80), 'PLAYING', '42']) {
    const reading = describe(frame({ photoFilter: name }), NOW)
    assert.equal(reading.title, name)
    assert.equal(reading.value, 'Playing')
  }
  // The words say what is on display. They never say it was chosen, selected or can be changed here.
  for (const state of ['playing', 'paused']) {
    const reading = describe(frame({ state }), NOW)
    const said = `${reading.title} ${reading.value} ${reading.detail} ${reading.glance ?? ''}`.replace(NAME, '')
    assert.doesNotMatch(said, /select|chos|pick|change|next|staged|pending|set /i)
    assert.match(said, /on display/)
    assert.equal(reading.glance, undefined)
    assert.equal(reading.note, undefined)
  }
  // An allowlisted message is still shown, after the words for the name.
  const noted = frame({ attributes: { message: 'Made-up note' } })
  assert.equal(describe(noted, NOW).detail, 'Filter on display · Made-up note')
  // The name adds no attribute row, and no identifier is shown anywhere.
  assert.deepEqual(attributeRows(frame(), NOW), [])
  assert.doesNotMatch(JSON.stringify(describe(frame(), NOW)), /frame_001/)
})

test('without a name the reading is the one shown before, in every state', () => {
  for (const [state, value, tone] of [['playing', 'Playing', 'on'], ['paused', 'Paused', 'idle'], ['idle', 'Idle', 'idle'], ['off', 'Off', 'idle'], ['made_up state', 'Made up state', 'on']] as const) {
    assert.deepEqual(describe(frame({ state, photoFilter: undefined }), NOW), { title: 'Made-up frame', value, detail: '', tone }, state)
    // A state that is not playing or paused reads the same with a name sent.
    if (state !== 'playing' && state !== 'paused') {
      assert.deepEqual(describe(frame({ state }), NOW), { title: 'Made-up frame', value, detail: '', tone }, state)
    }
  }
  for (const state of [null, 'unavailable']) {
    assert.deepEqual(describe(frame({ state }), NOW), { title: 'Made-up frame', value: 'Unavailable', detail: '', tone: 'na' })
  }
  assert.deepEqual(describe(frame({ state: 'unknown' }), NOW), { title: 'Made-up frame', value: 'Unknown', detail: '', tone: 'na' })
  // A number with a unit and a message keep their readings.
  const count = frame({ state: '12', photoFilter: undefined, attributes: { unit_of_measurement: 'photos', message: 'Made-up note' } })
  assert.deepEqual(describe(count, NOW), { title: 'Made-up frame', value: '12 photos', detail: 'Made-up note', tone: 'idle' })
})

test('a name that is no longer sent is cleared from the view', () => {
  const cache: EntryCache = new WeakMap()
  const other = raw({ label: 'Made-up counter', state: '12', photoFilter: undefined })
  const before = readView('home', { frame_001: raw(), other_002: other }, cache)
  assert.equal(before.byGroup.photos[0].photoFilter, NAME)
  // A diff replaces the value of the key it names. The entry it did not touch is kept.
  for (const next of [raw({ photoFilter: undefined }), raw({ photoFilter: '' }), raw({ state: 'idle' }), raw({ state: null }), raw({ photoFilter: 'sensor.made_up_frame' })]) {
    const after = readView('home', { frame_001: next, other_002: other }, cache)
    assert.equal('photoFilter' in after.byGroup.photos[0], false)
    assert.equal(describe(after.byGroup.photos[0], NOW).title, 'Made-up frame')
    assert.doesNotMatch(JSON.stringify(after.entries.map((entry) => describe(entry, NOW))), /Summer/)
    assert.equal(after.byGroup.photos[1], before.byGroup.photos[1])
    assert.equal(after.skipped, 0)
  }
  // A new name replaces the old one, and a paused frame keeps it.
  const renamed = readView('home', { frame_001: raw({ state: 'paused', photoFilter: 'Made-up Winter' }), other_002: other }, cache)
  assert.deepEqual(describe(renamed.byGroup.photos[0], NOW), { title: 'Made-up Winter', value: 'Paused', detail: 'Filter on display', tone: 'idle' })
})

// Rows under the heading in each of the twelve places, read from the card itself.
import { PLACE_ROWS as LINES } from '../src/core/weather-view.ts'

test('the named frame is first on the photos card and stays inside every place', () => {
  assert.equal(LINES.length, 12)
  assert.equal(Math.min(...LINES), 2)
  const plain = (key: string, state: string | null = '12'): Entry => frame({ label: `Made-up ${key}`, state, photoFilter: undefined }, key)
  const source = frame({ state: 'paused' }, 'p05')
  const group = [plain('p01'), plain('p02', 'idle'), plain('p03', null), plain('p04', 'playing'), source, plain('p06')]
  // Key order is kept for the rest, and the list handed in is not changed.
  assert.deepEqual(cardOrder(group).map((each) => each.key), ['p05', 'p01', 'p02', 'p03', 'p04', 'p06'])
  assert.deepEqual(group.map((each) => each.key), ['p01', 'p02', 'p03', 'p04', 'p05', 'p06'])
  // Without a name nothing is moved, and a name refused by the parser moves nothing either.
  const unnamed = group.map((each) => (each === source ? frame({ state: 'paused', photoFilter: 'made/up' }, 'p05') : each))
  assert.deepEqual(cardOrder(unnamed).map((each) => each.key), ['p01', 'p02', 'p03', 'p04', 'p05', 'p06'])
  // Other groups are not reordered by a name.
  assert.deepEqual(cardOrder([{ ...plain('p01'), group: 'movies' }, { ...source, group: 'movies' }]).map((each) => each.key), ['p01', 'p05'])

  for (const size of [1, 2, 3, 6]) {
    const entries = [...group.filter((each) => each !== source).slice(0, size - 1), source]
    LINES.forEach((room, place) => {
      const plan = planCard(entries, room, 32)
      const where = `place ${place}, ${size} entries`
      const top = plan.rows[0]
      assert.equal(top.entry, source, where)
      assert.deepEqual([top.lines, top.dense], [1, false], where)
      // The row carries the name and the state together.
      const reading = describe(top.entry, NOW)
      assert.deepEqual([reading.title, reading.value], [NAME, 'Paused'], where)
      // Rows, with the count of the hidden ones, never pass the rows the place holds.
      const used = plan.rows.length * (plan.tall ? 2 : 1) + (plan.hidden > 0 ? 1 : 0)
      assert.ok(used <= room, where)
      assert.ok(plan.rows.every((row) => row.lines === 1 && !row.dense), where)
      assert.equal(plan.rows.length + plan.hidden, size, where)
    })
  }
  // In a two-row place with more than two entries the named frame holds the one row left.
  const compact = planCard(group, 2, 22)
  assert.deepEqual([compact.rows.map((row) => row.entry.key), compact.hidden, compact.tall], [['p05'], 5, false])
  // With the place to itself the name has a line and the state the line under it.
  const alone = planCard([source], 2, 22)
  assert.deepEqual([alone.rows.length, alone.hidden, alone.tall], [1, 0, true])
})

test('the card and the detail sheet show the reading with no new control', () => {
  const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
  const sheet = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
  // The card is one button that opens the detail. Its rows show the title beside the value.
  assert.equal(card.match(/<button/g)?.length, 1)
  assert.match(card, /data-testid="group-\{group\}"/)
  assert.match(card, /<span class="grow ell">\{reading\.title\}<\/span>\s*<span class="val ell">\{reading\.glance \?\? reading\.value\}<\/span>/)
  // The sheet shows the value, then the title when it is not the label, under the entry's own test ID.
  assertFactCard(sheet, /\{#each entries as entry \(entry\.key\)\}\s*<FactCard \{entry\} now=\{\$now\} \/>/)
  assert.match(factCard, /const shown = \$derived\(reading \?\? sheetReading\(entry, now\)\)/)
  assert.match(factCard, /\{shown\.value\}<\/p>[\s\S]*?\{#if shown\.title !== entry\.label\}\s*<p>\{shown\.title\}<\/p>/)
  // The camera-only exit replaces the standard sheet header. All exits
  // dismiss the detail without triggering a device command.
  const cameraExit = /\{#if cctv\}\s*(<button\b[^]*?<\/button>)\s*\{:else\}/
  const exit = sheet.match(cameraExit)?.[1] ?? ''
  assert.match(exit, /class="exit-cctv" id="detail-back" aria-label="Back to Home"/)
  assert.match(exit, /onclick=\{\(\) => detail\.set\(null\)\}/)
  // After a fault the content has one button. It only draws the content again.
  const fault = /\{#snippet failed\(error, reset\)\}([^]*?)\{\/snippet\}/
  assert.deepEqual(sheet.match(fault)?.[1].match(/<button\b[^>]*>/g), ['<button type="button" class="chip" onclick={retryOf(error, reset)}>'])
  assert.ok(sheet.includes('const retryOf = (_error: unknown, reset: () => void) => reset'))
  const buttons = sheet.replace(cameraExit, '').replace(fault, '').replace(/\{#if alternate && [^}]+\}[^]*?\{\/if\}/, '').match(/<button\b[^]*?<\/button>/g) ?? []
  assert.equal(buttons.length, 2)
  assert.match(buttons[0], /data-sheet-handle/)
  assert.match(buttons[1], /id="detail-back"/)
  assert.match(buttons[1], /<Icon name="close" \/>Close/)
  for (const button of buttons) assert.match(button, /data-sheet-close/)
  for (const source of [factCard, facts]) assert.doesNotMatch(source, /<button\b/)
  // Only the photo card names the filter, beside its picture.
  assert.ok(card.includes('<PhotoGlance entry={frame} count={entries.length} open={() => tap({ target: null })} />'))
  assert.ok(sheet.includes('<PhotoGlance {entry} />'))
  for (const source of [card, sheet, factCard, facts]) assert.doesNotMatch(source, /photoFilter/)
  for (const source of [card, sheet, factCard, facts]) assert.doesNotMatch(source, /<(?:select|input|textarea|a)\b|\{@html/)
})

test('only an active photo sensor can carry a bounded frame reference', () => {
  const photoRevision = '0123456789abcdef01234567'
  for (const state of ['paused', 'playing']) assert.equal(frame({ state, photoRevision }).photoRevision, photoRevision)
  for (const patch of [{ state: 'idle' }, { kind: 'input_text' }, { group: 'music' }]) {
    assert.equal(frame({ photoRevision, ...patch }).photoRevision, undefined)
  }
  for (const value of [photoRevision + '/', photoRevision.toUpperCase(), photoRevision.slice(1), 'file.jpg', ['a'], null]) {
    assert.equal(frame({ photoRevision: value }).photoRevision, undefined)
  }
})

test('fetcher facts keep last and next runs separate from the filter on display', () => {
  const payload = {
    state: 'idle', lastFetch: '2030-12-31T00:00:00Z', lastFetchCount: 0, nextFetch: '2031-01-06T22:45:00Z',
  }
  const rows = (patch = {}) => attributeRows(frame({ ...payload, ...patch }), NOW)
  assert.deepEqual(rows().map(([name]) => name), ['Last fetch', 'Photos fetched', 'Next fetch'])
  assert.equal(rows()[1][1], '0')
  assert.deepEqual(rows({ lastFetchCount: -1 }).map(([name]) => name), ['Last fetch', 'Next fetch'])
  assert.deepEqual(rows({ lastFetch: '2030-02-30T12:00:00Z' }).map(([name]) => name), ['Next fetch'])
  assert.deepEqual(rows({ state: 'playing' }), [])
  assert.deepEqual(rows({ state: null }), [])
  assert.deepEqual(rows({ group: 'music' }), [])
})
