import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compile } from 'svelte/compiler'
import { planCard } from '../src/core/card.ts'
import { schoolBoard } from '../src/core/school-view.ts'
import { readSchool } from '../src/core/school-wire.ts'
import { describe, readView, type Entry } from '../src/core/view-model.ts'

// Synthetic rows only. No school, class, note or date here is a real one. The gateway words the card itself;
// gateway/tests/test_school_card.py covers the days, the reasons and the faults.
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

/** The entry as the sheet reads it when it opens. */
function entries(scheduleGlance: unknown, changes: Record<string, unknown> = {}): readonly Entry[] {
  return readView('home', { classes: { ...sensor, scheduleGlance, ...changes } }).entries.map(readSchool)
}

const dates = (rows: unknown) => entries(rows)[0].scheduleGlance

test('the sheet reads the dated rotations beside the week, whose reading and class names stay as they were', () => {
  for (const rows of [[TODAY, NEXT], [TODAY], [{ date: '2026-12-15', day: null, note: 'No school', icons: [] }, NEXT]]) assert.deepEqual(dates(rows), rows)
  const [entry] = entries([TODAY, NEXT])
  assert.deepEqual({ ...entry, scheduleGlance: undefined, school: undefined }, { ...entries(undefined)[0], scheduleGlance: undefined, school: undefined })
  assert.deepEqual(schoolBoard(entry.schoolDays, NOW)?.days.slice(0, 2).map((day) => day.rows[0].text), ['Science, Art, Math', 'Club, Music — Early release'])
  // Out of season there is no reading, and the rotation stays for the sheet.
  assert.deepEqual(entries([TODAY, NEXT], { state: null })[0].scheduleGlance, [TODAY, NEXT])
})

test('without the dated rotations the card keeps its summary as a wrapped note and the same week behind it', () => {
  const plain = entries(undefined)
  const [entry] = plain
  assert.equal(entry.scheduleGlance, undefined)
  assert.deepEqual([describe(entry, NOW).value, describe(entry, NOW).note], [SUMMARY, true])
  assert.equal(planCard(plain, 2, 36).rows[0].entry, entry)
  assert.equal(schoolBoard(entry.schoolDays, NOW)?.days[0].rows[0].text, 'Science, Art, Math')
})

test('only a Home schedule sensor carries the dated rotations', () => {
  for (const changes of [{ group: 'board' }, { kind: 'input_text' }]) {
    assert.equal(entries([TODAY, NEXT], changes)[0].scheduleGlance, undefined, JSON.stringify(changes))
  }
  assert.equal(readView('kitchen', { classes: { ...sensor, scheduleGlance: [TODAY, NEXT] } }).entries.length, 0)
})

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
const card = read('../src/views/GroupCard.svelte')
const rowsView = read('../src/views/ScheduleGlance.svelte')
const icon = read('../src/shell/Icon.svelte')

test('the card gives two rotation rows the full card, with a mark for an early release', () => {
  for (const [name, source] of [['GroupCard.svelte', card], ['ScheduleGlance.svelte', rowsView], ['Icon.svelte', icon]] as const) {
    assert.deepEqual(compile(source, { filename: name, generate: 'client' }).warnings.map((warning) => warning.code), [], name)
  }
  // One sensor fills the card. Two in the group list both readings instead.
  assert.ok(card.includes('entries.length === 1 ? entries[0].schoolCard : undefined'))
  assert.ok(card.includes("group === 'schedule' && school?.rows.length ? school : null"))
  assert.match(card, /\{:else if schedule\}\s*<ScheduleGlance card=\{schedule\} \{fresh\} \/>/)
  assert.ok(card.includes('class:schedule-ready={!!schedule}'))
  assert.ok(card.includes('.schedule-ready:not([data-arr]) > .head { position: absolute; clip-path: inset(50%); }'))
  // The summary fallback keeps its existing line budget.
  assert.match(card, /FIXED_LINES: Record<string, number> = \{[^}]*schedule: 2[^}]*\}/)
  assert.equal(card.match(/<button\b/g)?.length, 1)

  const markup = rowsView.replace(/<(script|style)[\s\S]*?<\/\1>/g, '')
  assert.match(markup, /^\s*<span class="rotation" data-testid="schedule-glance">\s*\{#each card\.rows as row, at \(at\)\}\s*<span class="rotation-row" data-testid="schedule-row">/)
  assert.ok(markup.includes('<Icon name={icon} set="subject" />'))
  for (const part of ["{fresh ? row.when : ''}", '{row.title}', "{row.day ?? '–'}", '{row.text}', 'schedule-partial']) assert.ok(markup.includes(part), part)
  assert.match(markup, /\{#if row\.text && row\.icons\.length\}\s*<span class="rotation-note" data-testid="schedule-note"><Icon name="clock-alert" \/><span>\{row\.text\}<\/span><\/span>/)
  assert.match(markup, /\{#if card\.flag && !at\}/)
  // Text and local outlines only: nothing to press, load or inject.
  assert.deepEqual([...new Set([...markup.matchAll(/<([A-Za-z][\w-]*)/g)].map((tag) => tag[1]))].sort(), ['Icon', 'span'])
  for (const source of [rowsView, icon]) {
    assert.doesNotMatch(source, /\bon[a-z]+=|href|src=|tabindex|role=|style=|url\(|\{@html|innerHTML|\bfetch\b|import\(|https?:/)
  }
  assert.match(icon, /<svg viewBox="0 0 24 24" aria-hidden="true"><path data-icon=\{name\} data-set=\{set\} d=\{path\} \/><path class="sun" d=\{name === 'weather-partlycloudy' \? '[^']+' : null\} \/><\/svg>/)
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
