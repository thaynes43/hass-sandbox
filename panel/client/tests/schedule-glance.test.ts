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
    rows: [{ ...TODAY, when: 'Today', dateLabel: 'Dec 15' }, { ...NEXT, when: 'Tomorrow', dateLabel: 'Dec 16' }],
    partial: false,
    off: false,
  })
  // One row is enough: today alone, or the next rotation alone on a day without school.
  assert.deepEqual(glance([TODAY])?.rows.map((row) => row.when), ['Today'])
  assert.deepEqual(glance([NEXT])?.rows.map((row) => row.when), ['Tomorrow'])
  // The next rotation may be past the week, so the weekday always has its date beside it.
  const far = (date: string) => glance([TODAY, { ...NEXT, date }])?.rows.slice(1).map((row) => [row.when, row.dateLabel])[0]
  assert.deepEqual([far('2026-12-21'), far('2026-12-22'), far('2027-01-04')],
    [['Monday', 'Dec 21'], ['Tuesday', 'Dec 22'], ['Monday', 'Jan 4']])
})

test('today is the civil date in New York, and a day that is over leaves at midnight', () => {
  // 04:30 UTC on the 16th is still the 15th in New York.
  assert.equal(glance([TODAY, NEXT], {}, Date.UTC(2026, 11, 16, 4, 30))?.rows[0].when, 'Today')
  // After midnight there the published today is yesterday. What was next is today, by its own date.
  assert.deepEqual(glance([TODAY, NEXT], {}, Date.UTC(2026, 11, 16, 5, 0, 5))?.rows.map((row) => [row.when, row.day]), [['Today', 4]])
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
  assert.deepEqual(glance([none, NEXT])?.rows[0], { ...none, when: 'Today', dateLabel: 'Dec 15' })
  assert.deepEqual(glance([{ ...TODAY, icons: [] }, NEXT])?.rows[0].icons, [])
  // A day off is a reading even when no later school day is listed. A day with classes and no number is not one.
  assert.deepEqual([glance([none])?.off, glance([none, NEXT])?.off, glance([TODAY, NEXT])?.off], [true, true, false])
  assert.equal(glance([{ ...TODAY, day: null }])?.off, false)
  assert.equal(glance([{ ...none, date: '2026-12-16' }])?.off, false, 'only today can be off today')
  // A hollow row is never drawn.
  assert.equal(glance([TODAY, { date: '2026-12-16', day: null, note: '', icons: [] }]), null)
  assert.equal(glance([TODAY, { date: '2026-12-16', day: null, note: '  ', icons: [] }]), null)
})

test('every day of a break names the reason and the first day back', () => {
  const back = { ...NEXT, date: '2027-01-04', note: '' }
  for (const day of ['24', '25', '27', '31']) {
    const read = glance([{ date: `2026-12-${day}`, day: null, note: 'Winter Break --No School', icons: [] }, back], {}, Date.UTC(2026, 11, Number(day), 17))
    assert.deepEqual(read?.rows.map((row) => [row.when, row.dateLabel, row.day, row.note]),
      [['Today', `Dec ${day}`, null, 'Winter Break · No School'], ['Monday', 'Jan 4', 4, '']])
    assert.equal(read?.off, true)
  }
  assert.deepEqual(glance([back], {}, Date.UTC(2027, 0, 4, 17))?.rows.map((row) => row.when), ['Today'])
  // The calendar's own hyphens, one way each. A hyphenated word keeps its hyphen.
  const words = (note: string) => glance([{ ...TODAY, note }])?.rows[0].note
  assert.deepEqual(['Holiday-No School', 'Early Release- Break', 'Early Release - PD', 'Snow make-up day'].map(words),
    ['Holiday · No School', 'Early Release · Break', 'Early Release · PD', 'Snow make-up day'])
})

test('a reported day off is never worded as a fault, and a fault is never worded as a day off', () => {
  const wire = (changes: Record<string, unknown>) => readView('home', { classes: { ...sensor, schoolDays: undefined, state: null, ...changes } }).entries[0]
  assert.deepEqual(describe(wire({ schoolOut: true }), NOW),
    { title: 'Schedule', value: 'No school. The next school day is not listed yet.', detail: '', tone: 'idle', note: true })
  assert.equal(scheduleGlance([wire({ schoolOut: true, scheduleGlance: [NEXT] })], NOW)?.rows[0].day, 4)
  for (const changes of [{}, { schoolOut: 'true' }, { state: 'error' }, { state: 'unavailable' }]) {
    const read = describe(wire(changes), NOW)
    assert.deepEqual([read.value, read.tone], ['Schedule is not updating', 'na'], JSON.stringify(changes))
  }
})

test('a note is retained up to 80 units, and an unknown icon token is kept for the neutral shape', () => {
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
  assert.equal(planCard(plain, 2, 36).rows[0].entry, entry)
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

test('the card gives two rotation rows the full card, with a mark for an early release', () => {
  for (const [name, source] of [['GroupCard.svelte', card], ['ScheduleGlance.svelte', rowsView], ['Icon.svelte', icon]] as const) {
    assert.deepEqual(compile(source, { filename: name, generate: 'client' }).warnings.map((warning) => warning.code), [], name)
  }
  assert.ok(card.includes("group === 'schedule' ? scheduleGlance(entries, $now) : null"))
  assert.match(card, /\{:else if schedule\}\s*<ScheduleGlance rows=\{schedule\.rows\} partial=\{schedule\.partial\} off=\{schedule\.off\} \/>/)
  assert.ok(card.includes('class:schedule-ready={!!schedule}'))
  assert.ok(card.includes('.schedule-ready:not([data-arr]) > .head { position: absolute; clip-path: inset(50%); }'))
  // The summary fallback keeps its existing line budget.
  assert.match(card, /FIXED_LINES: Record<string, number> = \{[^}]*schedule: 2[^}]*\}/)
  assert.equal(card.match(/<button\b/g)?.length, 1)

  const markup = rowsView.replace(/<(script|style)[\s\S]*?<\/\1>/g, '')
  assert.match(markup, /^\s*<span class="rotation" data-testid="schedule-glance">\s*\{#each rows as row, at \(row\.date\)\}\s*<span class="rotation-row" data-testid="schedule-row" data-date=\{row\.date\}>/)
  assert.ok(markup.includes('<Icon name={icon} set="subject" />'))
  for (const part of ['{row.when}', '{row.dateLabel}', "{row.day ?? '–'}", 'No classes listed', 'No school', 'schedule-partial']) assert.ok(markup.includes(part), part)
  assert.match(markup, /\{#if row\.note && row\.icons\.length\}\s*<span class="rotation-note" data-testid="schedule-note"><Icon name="clock-alert" \/><span>\{row\.note\}<\/span><\/span>/)
  assert.match(markup, /\{#if partial && at === 0\}/)
  // Text and local outlines only: nothing to press, load or inject.
  assert.deepEqual([...new Set([...markup.matchAll(/<([A-Za-z][\w-]*)/g)].map((tag) => tag[1]))].sort(), ['Icon', 'span'])
  for (const source of [rowsView, icon]) {
    assert.doesNotMatch(source, /\bon[a-z]+=|href|src=|tabindex|role=|style=|url\(|\{@html|innerHTML|\bfetch\b|import\(|https?:/)
  }
  assert.match(icon, /<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon=\{name\} data-set=\{set\} \/><path class="sun" d=\{name === 'weather-partlycloudy' \? '[^']+' : null\} \/><\/svg>/)
  // The mark is one more equal column beside the classes.
  assert.match(rowsView, /grid-auto-rows: minmax\(0, 1fr\)/)
  assert.match(rowsView, /grid-auto-columns: minmax\(0, 1fr\)/)
  assert.match(rowsView, /width: min\(30px, 100%\)/)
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
