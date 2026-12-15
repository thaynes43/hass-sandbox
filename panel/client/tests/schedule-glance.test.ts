import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compile } from 'svelte/compiler'
import { planCard } from '../src/core/card.ts'
import { schoolBoard, scheduleGlance } from '../src/core/school-view.ts'
import { describe, readView, type Entry } from '../src/core/view-model.ts'

// Synthetic rows only. No school, class, note or date here is a real one.
// Noon in New York on Tuesday 15 December 2026.
const NOW = Date.UTC(2026, 11, 15, 17)
const TODAY = { date: '2026-12-15', day: 3, note: '', icons: ['flask', 'palette', 'calculator-variant'] }
const NEXT = { date: '2026-12-16', day: 4, note: 'Early release', icons: ['school', 'music'] }
const SUMMARY = '2026-12-15 Day 3 — Science, Art, Math · 2026-12-16 Day 4 — Club, Music — Early release'
const WEEK = [
  { date: '2026-12-15', title: 'Day 3', text: 'Science, Art, Math', status: 'normal' },
  { date: '2026-12-16', title: 'Day 4', text: 'Club, Music — Early release', status: 'normal' },
]
const sensor = { label: 'Schedule', group: 'schedule', kind: 'sensor', state: SUMMARY, attributes: {}, schoolDays: WEEK }

function entries(scheduleGlance: unknown, changes: Record<string, unknown> = {}): readonly Entry[] {
  return readView('home', { classes: { ...sensor, scheduleGlance, ...changes } }).entries
}

function glance(rows: unknown, changes: Record<string, unknown> = {}, now = NOW) {
  return scheduleGlance(entries(rows, changes), now)
}

test('today and the next rotation are read in the publisher order with their day, icons and note', () => {
  const read = glance([{ ...TODAY, debug: 'internal' }, NEXT])
  assert.deepEqual(read, {
    rows: [{ ...TODAY, when: 'Today' }, { ...NEXT, when: 'Wed' }],
    partial: false,
  })
  // One row is enough: today alone, or the next rotation alone on a day without school.
  assert.deepEqual(glance([TODAY])?.rows.map((row) => row.when), ['Today'])
  assert.deepEqual(glance([NEXT])?.rows.map((row) => row.when), ['Wed'])
  // The next rotation may be past the week. A weekday alone would then name the wrong date.
  const far = (date: string) => glance([TODAY, { ...NEXT, date }])?.rows[1].when
  assert.deepEqual([far('2026-12-21'), far('2026-12-22'), far('2027-01-04')], ['Mon', 'Dec 22', 'Jan 4'])
})

test('today is the civil date in New York, and a row before it sends the card back to the text', () => {
  // 04:30 UTC on the 16th is still the 15th in New York.
  assert.equal(glance([TODAY, NEXT], {}, Date.UTC(2026, 11, 16, 4, 30))?.rows[0].when, 'Today')
  // After midnight there the published today is yesterday: nothing is renamed or dropped to fit.
  assert.equal(glance([TODAY, NEXT], {}, Date.UTC(2026, 11, 16, 5, 30)), null)
  assert.equal(glance([TODAY], {}, Date.UTC(2026, 11, 16, 5, 30)), null)
  assert.equal(glance([NEXT], {}, Date.UTC(2026, 11, 16, 5, 30))?.rows[0].when, 'Today')
  for (const clock of [NaN, Infinity, 9e15]) assert.equal(glance([TODAY, NEXT], {}, clock), null)
})

test('partial shows from the summary or from a row of the week, and not otherwise', () => {
  assert.equal(glance([TODAY, NEXT], { state: `Partial · ${SUMMARY}` })?.partial, true)
  assert.equal(glance([TODAY, NEXT], { schoolDays: WEEK.map((day) => ({ ...day, status: 'partial' })) })?.partial, true)
  assert.equal(glance([TODAY, NEXT], { schoolDays: undefined })?.partial, false)
  assert.equal(glance([TODAY, NEXT], { state: `About Partial · ${SUMMARY}` })?.partial, false)
})

test('a day without classes or with only a note is kept beside a day that has classes', () => {
  const none = { date: '2026-12-15', day: null, note: 'No school', icons: [] }
  assert.deepEqual(glance([none, NEXT])?.rows[0], { ...none, when: 'Today' })
  assert.deepEqual(glance([{ ...TODAY, icons: [] }, NEXT])?.rows[0].icons, [])
  // No day with icons anywhere: the text says more than two bare rows would.
  assert.equal(glance([none]), null)
  assert.equal(glance([{ ...TODAY, icons: [] }, { ...NEXT, day: null }]), null)
  // A hollow row is never drawn.
  assert.equal(glance([TODAY, { date: '2026-12-16', day: null, note: '', icons: [] }]), null)
  assert.equal(glance([TODAY, { date: '2026-12-16', day: null, note: '  ', icons: [] }]), null)
})

test('a note is shown as sent up to 80 units, and an unknown icon token is kept for the neutral shape', () => {
  const note = `${'n'.repeat(78)}😀`
  assert.equal(glance([{ ...TODAY, note }])?.rows[0].note, note)
  assert.equal(glance([{ ...TODAY, note: `${note}!` }]), null)
  assert.deepEqual(glance([{ ...TODAY, icons: ['home', 'telescope', 'flask'] }])?.rows[0].icons, ['home', 'telescope', 'flask'])
  assert.equal(glance([{ ...TODAY, icons: Array(9).fill('school') }])?.rows[0].icons.length, 9)
})

test('a malformed glance is dropped whole and the summary, the week and the detail stay as they were', () => {
  const plain = readView('home', { classes: sensor }).entries
  for (const [name, rows] of Object.entries({
    missing: undefined,
    null: null,
    text: 'flask',
    object: { 0: TODAY },
    empty: [],
    three: [TODAY, NEXT, { ...NEXT, date: '2026-12-17' }],
    'row not an object': [TODAY, 'next'],
    'row null': [null],
    'no date': [{ ...TODAY, date: undefined }],
    'impossible date': [{ ...TODAY, date: '2026-02-30' }],
    'date with a time': [{ ...TODAY, date: '2026-12-15T08:00' }],
    'short date': [{ ...TODAY, date: '26-12-15' }],
    'same date twice': [TODAY, { ...NEXT, date: TODAY.date }],
    'dates out of order': [NEXT, TODAY],
    'day zero': [{ ...TODAY, day: 0 }],
    'day seven': [{ ...TODAY, day: 7 }],
    'day and a half': [{ ...TODAY, day: 2.5 }],
    'day as text': [{ ...TODAY, day: '3' }],
    'day true': [{ ...TODAY, day: true }],
    'day missing': [{ ...TODAY, day: undefined }],
    'note missing': [{ ...TODAY, note: undefined }],
    'note null': [{ ...TODAY, note: null }],
    'note with a line break': [{ ...TODAY, note: 'Early\nrelease' }],
    'note with a direction override': [{ ...TODAY, note: 'Early ‮release' }],
    'note with half a pair': [{ ...TODAY, note: 'Early \ud83d' }],
    'icons missing': [{ ...TODAY, icons: undefined }],
    'icons as text': [{ ...TODAY, icons: 'flask' }],
    'ten icons': [{ ...TODAY, icons: Array(10).fill('flask') }],
    'icon not text': [{ ...TODAY, icons: ['flask', 7] }],
    'icon with a prefix': [{ ...TODAY, icons: ['mdi:flask'] }],
    'icon with markup': [{ ...TODAY, icons: ['<svg>'] }],
    'icon with a quote': [{ ...TODAY, icons: ['flask"]'] }],
    'icon in capitals': [{ ...TODAY, icons: ['Flask'] }],
    'icon empty': [{ ...TODAY, icons: [''] }],
    'icon too long': [{ ...TODAY, icons: ['a'.repeat(25)] }],
    'second row bad': [TODAY, { ...NEXT, icons: ['flask', null] }],
  })) {
    const read = entries(rows)
    assert.equal(read[0].scheduleGlance, undefined, name)
    assert.deepEqual(read, plain, name)
    assert.equal(scheduleGlance(read, NOW), null, name)
  }
  // The fallback is the reading the card had before: the summary as a wrapped note, and the same week behind it.
  const [entry] = plain
  assert.deepEqual([describe(entry, NOW).value, describe(entry, NOW).note], [SUMMARY, true])
  assert.equal(planCard(plain, 2, false, 36).rows[0].entry, entry)
  assert.equal(schoolBoard(entry.schoolDays, NOW)?.days[0].rows[0].text, 'Science, Art, Math')
})

test('only a Home schedule sensor with a reading carries the glance, and the week keeps its class names', () => {
  const rows = [TODAY, NEXT]
  for (const changes of [{ group: 'lunch' }, { group: 'board' }, { kind: 'input_text' }, { state: null }, { state: 'unavailable' }, { state: 'unknown' }]) {
    assert.equal(entries(rows, changes)[0].scheduleGlance, undefined, JSON.stringify(changes))
  }
  assert.equal(readView('kitchen', { classes: { ...sensor, scheduleGlance: rows } }).entries.length, 0)
  // Two entries in the group: the card lists both as before.
  const two = readView('home', { a: { ...sensor, scheduleGlance: rows }, b: { ...sensor, scheduleGlance: rows } }).entries
  assert.equal(scheduleGlance(two, NOW), null)
  assert.equal(scheduleGlance([], NOW), null)
  // The glance adds to the entry and takes nothing from it.
  const [entry] = entries(rows)
  assert.deepEqual({ ...entry, scheduleGlance: undefined }, { ...readView('home', { classes: sensor }).entries[0], scheduleGlance: undefined })
  assert.deepEqual(schoolBoard(entry.schoolDays, NOW)?.days.slice(0, 2).map((day) => day.rows[0].text), ['Science, Art, Math', 'Club, Music — Early release'])
  // Other groups are read as before, glance field or not.
  const other = { label: 'Lunch', group: 'lunch', kind: 'sensor', state: 'Soup', attributes: {} }
  assert.deepEqual(readView('home', { menu: { ...other, scheduleGlance: rows } }).entries, readView('home', { menu: other }).entries)
})

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
const card = read('../src/views/GroupCard.svelte')
const rowsView = read('../src/views/ScheduleGlance.svelte')
const icon = read('../src/shell/Icon.svelte')
const app = read('../src/styles/app.css')

test('the card draws the rows in the agreed hooks, inside its one button and its two fixed lines', () => {
  for (const [name, source] of [['GroupCard.svelte', card], ['ScheduleGlance.svelte', rowsView], ['Icon.svelte', icon]] as const) {
    assert.deepEqual(compile(source, { filename: name, generate: 'client' }).warnings.map((warning) => warning.code), [], name)
  }
  assert.ok(card.includes("group === 'schedule' ? scheduleGlance(entries, $now) : null"))
  assert.match(card, /\{:else if schedule\}\s*<ScheduleGlance rows=\{schedule\.rows\} \/>/)
  assert.match(card, /\{:else if schedule\?\.partial\}\s*<span class="school-flag" data-testid="schedule-partial">Partial<\/span>/)
  // Two rows of the card's 30 px line, as the fixed place allows.
  assert.match(card, /FIXED_LINES: Record<string, number> = \{[^}]*schedule: 2[^}]*\}/)
  assert.equal(card.match(/<button\b/g)?.length, 1)

  const markup = rowsView.replace(/<script[\s\S]*?<\/script>/, '')
  assert.match(markup, /^\s*<span data-testid="schedule-glance">\s*\{#each rows as row \(row\.date\)\}\s*<span class="reading schedule-row" data-testid="schedule-row" data-date=\{row\.date\}>/)
  assert.ok(markup.includes('<Icon name={icon} set="subject" />'))
  for (const part of ['{row.when}', "{row.day ? `Day ${row.day}` : ''}", '{row.note}']) assert.ok(markup.includes(part), part)
  // Text and local outlines only: nothing to press, load or inject.
  assert.deepEqual([...new Set([...markup.matchAll(/<([A-Za-z][\w-]*)/g)].map((tag) => tag[1]))].sort(), ['Icon', 'span'])
  for (const source of [rowsView, icon]) {
    assert.doesNotMatch(source, /\bon[a-z]+=|href|src=|tabindex|role=|style=|url\(|\{@html|innerHTML|\bfetch\b|import\(|https?:/)
  }
  assert.match(icon, /<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon=\{name\} data-set=\{set\} \/><\/svg>/)
  // The row keeps the card's line height: the stylesheet gives the new parts a width and never a height of their own.
  const rules = [...app.matchAll(/^(\.sched-[^{]*)\{([^}]*)\}/gm)]
  assert.deepEqual(rules.map((rule) => rule[1].trim()), ['.sched-when', '.sched-day', '.sched-icons', '.sched-icons svg'])
  for (const rule of rules.slice(0, 3)) assert.doesNotMatch(rule[2], /height|margin|padding|position|font/, rule[1])
  assert.match(rules[2][2], /overflow: hidden/)
  assert.match(rules[3][2], /^\s*flex: 0 1 22px;\s*min-width: 0;\s*width: 22px;\s*height: 22px;\s*$/)
})

test('every icon the publisher can name has a local outline, and any other token gets the neutral one', () => {
  // The vocabulary is the schedule app's own rules without the prefix, and the fallback for a class with no rule.
  const app = read('../../../appdaemon/apps/school_schedule_app/school_schedule_app.py')
  const rules = /DEFAULT_ICON_RULES[^=]*= \[([\s\S]*?)\n\]/.exec(app)?.[1] ?? ''
  const tokens = [...rules.matchAll(/"icon": "mdi:([a-z-]+)"/g)].map((match) => match[1])
  assert.equal(tokens.length, 19)
  assert.ok(['flask', 'palette', 'calculator-variant'].every((token) => tokens.includes(token)))

  const style = /<style>([\s\S]*)<\/style>/.exec(icon)?.[1] ?? ''
  const shapes = [...style.matchAll(/^\s*path(\[data-set\])?\[data-icon(?:="([a-z-]+)")?\] \{ d: path\("([^"]+)"\); \}$/gm)]
  assert.equal(shapes.length, style.split('\n').filter((line) => line.includes('{')).length, 'every rule is one static path')
  const subjects = shapes.filter((shape) => shape[1])
  // The neutral rule comes first in the set. With two attributes it outranks every shape outside the set, so a
  // token such as "home" cannot borrow one of those.
  assert.equal(subjects[0][2], undefined)
  assert.ok(shapes.indexOf(subjects[0]) > shapes.findLastIndex((shape) => !shape[1]))
  assert.deepEqual(subjects.slice(1).map((shape) => shape[2]).sort(), [...tokens, 'school'].sort())
  for (const shape of subjects) {
    assert.match(shape[3], /^M[\d\s.,MLHVCSQTAZmlhvcsqtaz-]+$/, shape[2] ?? 'neutral')
    if (shape[2]) assert.notEqual(shape[3], subjects[0][3], shape[2])
  }
})
