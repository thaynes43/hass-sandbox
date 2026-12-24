import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { cardOrder, planCard } from '../src/core/card.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { describe, parseEntry, readView, type Entry, type EntryCache } from '../src/core/view-model.ts'
import { assertFactCard, factCard, facts } from './fact-card-source.ts'
import { sent } from './helpers.ts'
import { said } from './said.ts'

// The filter a photo frame has on display (OP1255). Every name, key and label below is made up for the test.
// Which names may be shown, and that only a playing or paused photo frame has one, is the gateway's: its
// test_photo_filter.py, test_photo_frame.py, test_photo_fetch.py and test_home_wire.py hold that contract.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()
const NAME = 'Made-up Summer & Lake 2031'

function raw(patch: Record<string, unknown> = {}): Record<string, unknown> {
  return sent({ label: 'Made-up frame', group: 'photos', kind: 'sensor', state: 'playing', attributes: {}, photoFilter: NAME, ...patch })
}

function frame(patch: Record<string, unknown> = {}, key = 'frame_001'): Entry {
  const parsed = parseEntry(key, raw(patch))
  assert.ok(parsed)
  return parsed
}

/** The same with the words that the gateway gives it. */
const told = (patch?: Record<string, unknown>) => said(frame(patch))

const named = (value: unknown, patch: Record<string, unknown> = {}): string | undefined => frame({ ...patch, photoFilter: value }).photoFilter

test('the filter name is kept as sent', () => {
  for (const name of ['A', 'a'.repeat(80), 'Été à la mer', '夏の思い出', 'Kids 👨‍👩‍👧 2031', "Nana's 80th", 'Tom & Jerry', 'Best of 2031: July', 'No. 5', 'Vol. 2', 'Sea & Sky', 'Road (B&W)', '100%', 'Made-up (wide) [set] #3', '  Padded  ']) {
    assert.equal(named(name), name, name)
  }
})

test('the reading names the filter on display beside Playing or Paused, in the words sent', () => {
  assert.deepEqual(describe(told(), NOW), { title: NAME, value: 'Playing', detail: 'Filter on display', tone: 'on' })
  assert.deepEqual(describe(told({ state: 'paused' }), NOW), { title: NAME, value: 'Paused', detail: 'Filter on display', tone: 'idle' })
  // Nothing is trimmed, cut, cased or reworded.
  for (const name of ['made-up lower case', '  Padded  ', 'a'.repeat(80), 'PLAYING', '42']) {
    const reading = describe(told({ photoFilter: name }), NOW)
    assert.equal(reading.title, name)
    assert.equal(reading.value, 'Playing')
  }
  // The words say what is on display. They never say it was chosen, selected or can be changed here.
  for (const state of ['playing', 'paused']) {
    const reading = describe(told({ state }), NOW)
    const said = `${reading.title} ${reading.value} ${reading.detail} ${reading.glance ?? ''}`.replace(NAME, '')
    assert.doesNotMatch(said, /select|chos|pick|change|next|staged|pending|set /i)
    assert.match(said, /on display/)
    assert.equal(reading.glance, undefined)
    assert.equal(reading.note, undefined)
  }
  // An allowlisted message is still shown, after the words for the name.
  const noted = told({ attributes: { message: 'Made-up note' } })
  assert.equal(describe(noted, NOW).detail, 'Filter on display · Made-up note')
  // The name adds no attribute row, and no identifier is shown anywhere.
  assert.deepEqual(attributeRows(frame(), NOW), [])
  assert.doesNotMatch(JSON.stringify(describe(told(), NOW)), /frame_001/)
})

test('without a name the reading is the one shown before, in every state', () => {
  for (const [state, value, tone] of [['playing', 'Playing', 'on'], ['paused', 'Paused', 'idle'], ['idle', 'Idle', 'idle'], ['off', 'Off', 'idle'], ['made_up state', 'Made up state', 'on']] as const) {
    assert.deepEqual(describe(told({ state, photoFilter: undefined }), NOW), { title: 'Made-up frame', value, detail: '', tone }, state)
  }
  for (const state of [null, 'unavailable']) {
    assert.deepEqual(describe(told({ state, photoFilter: undefined }), NOW), { title: 'Made-up frame', value: 'Unavailable', detail: '', tone: 'na' })
  }
  assert.deepEqual(describe(told({ state: 'unknown', photoFilter: undefined }), NOW), { title: 'Made-up frame', value: 'Unknown', detail: '', tone: 'na' })
  // A number with a unit and a message keep their readings.
  const count = told({ state: '12', photoFilter: undefined, attributes: { unit_of_measurement: 'photos', message: 'Made-up note' } })
  assert.deepEqual(describe(count, NOW), { title: 'Made-up frame', value: '12 photos', detail: 'Made-up note', tone: 'idle' })
})

test('a name that is no longer sent is cleared from the view', () => {
  const cache: EntryCache = new WeakMap()
  const other = { ...told({ label: 'Made-up counter', state: '12', photoFilter: undefined }) }
  const before = readView('home', { frame_001: told(), other_002: other }, cache)
  assert.equal(before.byGroup.photos[0].photoFilter, NAME)
  // A diff replaces the value of the key it names. The entry it did not touch is kept.
  for (const state of ['playing', 'idle', null]) {
    const next = told({ state, photoFilter: undefined })
    const after = readView('home', { frame_001: next, other_002: other }, cache)
    assert.equal('photoFilter' in after.byGroup.photos[0], false)
    assert.equal(describe(after.byGroup.photos[0], NOW).title, 'Made-up frame')
    assert.doesNotMatch(JSON.stringify(after.entries.map((entry) => describe(entry, NOW))), /Summer/)
    assert.equal(after.byGroup.photos[1], before.byGroup.photos[1])
    assert.equal(after.skipped, 0)
  }
  // A new name replaces the old one, and a paused frame keeps it.
  const renamed = readView('home', { frame_001: told({ state: 'paused', photoFilter: 'Made-up Winter' }), other_002: other }, cache)
  assert.deepEqual(describe(renamed.byGroup.photos[0], NOW), { title: 'Made-up Winter', value: 'Paused', detail: 'Filter on display', tone: 'idle' })
})

// Rows under the heading in each of the twelve places, read from the card itself.
import { PLACE_ROWS as LINES } from '../src/core/weather-view.ts'

test('the named frame is first on the photos card and stays inside every place', () => {
  assert.equal(LINES.length, 12)
  assert.equal(Math.min(...LINES), 2)
  const plain = (key: string, state: string | null = '12'): Entry => frame({ label: `Made-up ${key}`, state, photoFilter: undefined }, key)
  const source = said(frame({ state: 'paused' }, 'p05'))
  const group = [plain('p01'), plain('p02', 'idle'), plain('p03', null), plain('p04', 'playing'), source, plain('p06')]
  // Key order is kept for the rest, and the list handed in is not changed.
  assert.deepEqual(cardOrder(group).map((each) => each.key), ['p05', 'p01', 'p02', 'p03', 'p04', 'p06'])
  assert.deepEqual(group.map((each) => each.key), ['p01', 'p02', 'p03', 'p04', 'p05', 'p06'])
  // Without a name nothing is moved.
  const unnamed = group.map((each) => (each === source ? frame({ state: 'paused', photoFilter: undefined }, 'p05') : each))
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
  const cameraExit = /\{#if cctv\}\s*(<button\b[^]*?<\/button>)\s*\{@render old\(\)\}\s*\{:else\}/
  const exit = sheet.match(cameraExit)?.[1] ?? ''
  assert.match(exit, /class="exit-cctv" id="detail-back" aria-label="Back to Home"/)
  assert.match(exit, /onclick=\{\(\) => detail\.set\(null\)\}/)
  // After a fault the content has the message of every fault. Its buttons only draw the content again and close the sheet.
  const fault = /\{#snippet failed\(error, reset\)\}([^]*?)\{\/snippet\}/
  assert.equal(sheet.match(fault)?.[1].trim(), "<Lost label={title ?? ''} lost={false} retry={retryOf(error, reset)} to={$route.label} back={() => detail.set(null)} />")
  const lost = readFileSync(new URL('../src/shell/Lost.svelte', import.meta.url), 'utf8')
  assert.deepEqual(lost.match(/<button\b[^]*?<\/button>/g), [
    '<button type="button" class="chip" onclick={() => { if (lost) version.again(); retry?.() }}>Try again</button>',
    '<button type="button" class="chip" onclick={back}>Back to {to}</button>',
  ])
  assert.ok(sheet.includes('const retryOf = (_error: unknown, reset: () => void) => reset'))
  const buttons = sheet.replace(cameraExit, '').replace(fault, '').replace(/\{#if (?:alternate && [^}]+|followable\.length)\}[^]*?\{\/if\}/g, '').match(/<button\b[^]*?<\/button>/g) ?? []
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

test('a playing or paused frame keeps the reference to its photo', () => {
  const photoRevision = '0123456789abcdef01234567'
  for (const state of ['paused', 'playing']) assert.equal(frame({ state, photoRevision }).photoRevision, photoRevision)
})

test('fetcher facts keep last and next runs separate from the filter on display', () => {
  const payload = {
    state: 'idle', lastFetch: '2030-12-31T00:00:00Z', lastFetchCount: 0, nextFetch: '2031-01-06T22:45:00Z',
  }
  const rows = (patch = {}) => attributeRows(frame({ ...payload, ...patch }), NOW)
  assert.deepEqual(rows().map(([name]) => name), ['Last fetch', 'Photos fetched', 'Next fetch'])
  assert.equal(rows()[1][1], '0')
  assert.deepEqual(rows({ lastFetchCount: undefined }).map(([name]) => name), ['Last fetch', 'Next fetch'])
  assert.deepEqual(rows({ lastFetch: undefined, lastFetchCount: undefined }).map(([name]) => name), ['Next fetch'])
  assert.deepEqual(attributeRows(frame(), NOW), [])
})
