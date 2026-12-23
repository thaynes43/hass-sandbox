import assert from 'node:assert/strict'
import test from 'node:test'
import { rotationMatrix } from '../src/core/schedule-detail.ts'
import { readSchool } from '../src/core/school-wire.ts'
import { readView } from '../src/core/view-model.ts'

const now = Date.UTC(2025, 2, 10, 16)
const science = { period: '1', name: 'Science', icon: 'flask', who: 'Mx. Alder · Room 7', course: 'Science of made-up things' }
const lunch = { period: '2', name: 'Lunch', icon: 'food', quiet: true }
const art = { period: '3', name: 'Art', icon: 'palette' }
const cycle = { status: 'partial', periods: 3, days: [[science, art], [{ ...science, course: undefined }, lunch, art], [], [], [], [art, art]] }
const schoolDays = [
  { date: '2025-03-10', title: 'Day 1', status: 'normal', text: 'Science, Art' },
  { date: '2025-03-11', title: 'Schedule', status: 'normal', text: 'No school' },
  { date: '2025-03-12', title: 'Day 2', status: 'normal', text: 'Science, Gym, Art' },
]
function entry(scheduleCycle: unknown, changes = {}) {
  return readSchool(readView('home', { rotation: {
    label: 'Rotation', group: 'schedule', kind: 'sensor', state: 'Today', attributes: {},
    schoolDays, scheduleCycle, ...changes,
  } }).entries[0])
}

test('the rotation keeps every class with its row, and explains each subject once', () => {
  const matrix = rotationMatrix(entry(cycle), now)
  assert.ok(matrix)
  assert.equal(matrix.partial, true)
  assert.deepEqual(matrix.columns.map(column => column.tag), ['Today', 'Wednesday', '', '', '', ''])
  assert.deepEqual(matrix.columns.map(column => column.day), [1, 2, 3, 4, 5, 6])
  // The teacher, the room and the quiet periods stay with the class. Two classes in one period stay two.
  assert.deepEqual(matrix.columns[0].classes, [science, art])
  assert.deepEqual(matrix.columns[1].classes.slice(1), [lunch, art])
  assert.deepEqual(matrix.columns[5].classes, [art, art])
  // The full name stays, also where another day does not give it.
  assert.deepEqual(matrix.legend, [science, art, lunch])
  assert.equal(rotationMatrix(entry(cycle), Date.UTC(2025, 2, 11, 4))?.columns[1].tag, 'Tomorrow')
  assert.equal(rotationMatrix(entry(cycle, { schoolDays: [] }), now)?.columns[0].tag, '')
})

test('the later published rotation can lie outside the weekly date buttons', () => {
  const scheduleGlance = [{ date: '2025-03-18', day: 6, note: '', icons: ['palette'] }]
  const matrix = rotationMatrix(entry(cycle, { schoolDays: [], scheduleGlance }), now)
  assert.equal(matrix?.columns[5].tag, 'Tue, Mar 18')
})

test('without a rotation there is no matrix and the dated rows stay usable', () => {
  const model = entry(undefined)
  assert.equal(rotationMatrix(model, now), null)
  assert.deepEqual(model.schoolDays, schoolDays)
  assert.equal(model.state, 'Today')
  assert.equal(rotationMatrix(entry(cycle, { kind: 'calendar' }), now), null)
})
