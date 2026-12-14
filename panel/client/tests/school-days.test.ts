import assert from 'node:assert/strict'
import test from 'node:test'
import { readView } from '../src/core/view-model.ts'

const meal = { date: '2026-12-15', title: 'North', text: 'Soup', status: 'normal' }
const entry = { label: 'School', group: 'lunch', kind: 'sensor', state: 'Current menu', attributes: {} }
function days(schoolDays: unknown, changes = {}) {
  return readView('home', { menu: { ...entry, ...changes, schoolDays } }).entries[0].schoolDays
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
    const [result] = readView('home', { menu: { ...entry, schoolDays } }).entries
    assert.equal(result.schoolDays, undefined)
    assert.equal(result.state, entry.state)
  }
})
