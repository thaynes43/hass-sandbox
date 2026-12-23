import assert from 'node:assert/strict'
import test from 'node:test'
import { readSchool } from '../src/core/school-wire.ts'
import { readView } from '../src/core/view-model.ts'

const meal = { date: '2026-12-15', title: 'North', text: 'Soup', status: 'normal' }
const entry = { label: 'School', group: 'lunch', kind: 'sensor', state: 'Current menu', attributes: {} }
function days(schoolDays: unknown, changes = {}) {
  return readSchool(readView('home', { menu: { ...entry, ...changes, schoolDays } }).entries[0]).schoolDays
}

test('school details keep only the approved display fields and status for this group', () => {
  assert.deepEqual(days([{ ...meal, debug: 'internal' }]), [meal])
  const stale = { ...meal, status: 'stale' }
  const partial = { ...meal, status: 'partial' }
  assert.deepEqual(days([stale]), [stale])
  assert.deepEqual(days([partial], { group: 'schedule' }), [partial])
  assert.equal(days([partial]), undefined)
  assert.equal(days([stale], { group: 'schedule' }), undefined)
  assert.equal(days([meal], { group: 'weather' }), undefined)
  assert.equal(days([meal], { kind: 'input_text' }), undefined)
})

test('a malformed optional week cannot break or replace the Home summary', () => {
  for (const schoolDays of [
    null, [], {}, [null], Array(29).fill(meal), [{ ...meal, date: '2026-02-29' }],
    [{ ...meal, text: 'A'.repeat(513) }], [{ ...meal, title: '' }], [{ ...meal, status: 'ok' }],
  ]) {
    const result = readSchool(readView('home', { menu: { ...entry, schoolDays } }).entries[0])
    assert.equal(result.schoolDays, undefined)
    assert.equal(result.state, entry.state)
  }
})

test('schedule class lines retain the note, ordered repeated classes and legacy text', () => {
  const classLines = 'Early release\nPeriod 6B1 · 8:20–9:15 AM · English\nPeriod 6B1 · 8:20–9:15 AM · English\nPeriod 2 · 9:20–10:15 AM · Art'
  for (const status of ['normal', 'partial']) {
    const row = { ...meal, status, classLines }
    assert.deepEqual(days([row], { group: 'schedule' }), [row])
  }
  assert.deepEqual(days([{ ...meal, classLines }]), [meal])
  assert.deepEqual(days([{ ...meal, menuLines: 'Soup\nBread', classLines }]), [{ ...meal, menuLines: 'Soup\nBread' }])
  assert.deepEqual(days([{ ...meal, menuLines: 'Soup\nBread', classLines }], { group: 'schedule' }), [{ ...meal, classLines }])
})

test('schedule class lines use the full 4096 UTF-16-unit limit without truncating', () => {
  for (const classLines of ['A'.repeat(4096), '🎨'.repeat(2048)]) {
    assert.deepEqual(days([{ ...meal, classLines }], { group: 'schedule' }), [{ ...meal, classLines }])
  }
  for (const classLines of ['A'.repeat(4097), `${'🎨'.repeat(2048)}A`]) {
    assert.deepEqual(days([{ ...meal, classLines }], { group: 'schedule' }), [meal])
  }
})

test('malformed optional schedule class lines fall back to legacy text and preserve Home', () => {
  for (const classLines of [
    null, undefined, false, 12, [], {}, '', ' \n ',
    'English\n\nArt', 'Art\n'.repeat(33) + 'Music', 'English\tArt', 'English\r\nArt', 'English\0Art', 'English\u0085Art',
    'English\u2028Art', 'English\u2029Art', 'English\u202eArt',
    'English\u2066Art', 'English\ud800Art', 'English\udfffArt',
  ]) {
    const result = readSchool(readView('home', { schedule: { ...entry, group: 'schedule', schoolDays: [{ ...meal, classLines }] } }).entries[0])
    assert.deepEqual(result.schoolDays, [meal])
    assert.equal(result.state, entry.state)
    assert.equal('classLines' in result.schoolDays![0], false)
  }
})
