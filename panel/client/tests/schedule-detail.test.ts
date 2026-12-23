import assert from 'node:assert/strict'
import test from 'node:test'
import { classLine, rotationMatrix } from '../src/core/schedule-detail.ts'
import { readSchool } from '../src/core/school-wire.ts'
import { readView } from '../src/core/view-model.ts'

const now = Date.UTC(2025, 2, 10, 16)
const science = { period: '6B1', name: 'Science', icon: 'flask' }
const art = { period: '6B3', name: 'Art', icon: 'palette' }
const gym = { period: '6B2', name: 'Gym', icon: 'run' }
const cycle = { status: 'partial', days: [[science, art], [science, gym, art], [], [], [], [art, art]] }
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

test('the rotation merges skipped periods, preserves repeated classes and explains each subject once', () => {
  const matrix = rotationMatrix(entry(cycle), now)
  assert.ok(matrix)
  assert.equal(matrix.partial, true)
  assert.deepEqual(matrix.periods, ['6B1', '6B2', '6B3'])
  assert.deepEqual(matrix.columns.map(column => column.tag), ['Today', 'Wednesday', '', '', '', ''])
  assert.deepEqual(matrix.columns[5].cells.get('6B3'), [art, art])
  assert.deepEqual(matrix.legend, [science, art, gym])
  assert.equal(rotationMatrix(entry(cycle), Date.UTC(2025, 2, 11, 4))?.columns[1].tag, 'Tomorrow')
  assert.equal(rotationMatrix(entry(cycle, { schoolDays: [] }), now)?.columns[0].tag, '')
})

test('the later published rotation can lie outside the weekly date buttons', () => {
  const scheduleGlance = [{ date: '2025-03-18', day: 6, note: '', icons: ['palette'] }]
  const matrix = rotationMatrix(entry(cycle, { schoolDays: [], scheduleGlance }), now)
  assert.equal(matrix?.columns[5].tag, 'Tue, Mar 18')
})

test('bad rotation fields leave dated rows and legacy summaries usable', () => {
  for (const days of [[], [[]], Array(6).fill([]), [Array(33).fill(art), [], [], [], [], []],
    ...[{ name: 'A'.repeat(65) }, { icon: 'mdi:flask' }, { name: 'A\nB' }, { period: 'B 3' }, { period: false }]
      .map(change => [[{ ...art, ...change }], [], [], [], [], []])]) {
    const model = entry({ days, status: 'normal' })
    assert.equal(rotationMatrix(model, now), null)
    assert.deepEqual(model.schoolDays, schoolDays)
    assert.equal(model.state, 'Today')
  }
  assert.equal(rotationMatrix(entry(cycle, { group: 'lunch' }), now), null)
  assert.equal(rotationMatrix(entry(cycle, { state: 'unavailable' }), now), null)
  assert.equal(rotationMatrix(entry(cycle, { kind: 'calendar' }), now), null)
})

test('class lines preserve notes, unstructured labels and optional clock ranges', () => {
  for (const line of ['Early release', 'History · Studio', 'Period 2']) {
    assert.deepEqual(classLine(line), { prefix: '', name: line })
  }
  for (const prefix of ['Period 6B1 · ', '11:45 AM–12:05 PM · ', 'Period A · 8:15–9:05 AM · ']) {
    assert.deepEqual(classLine(prefix + 'Art'), { prefix, name: 'Art' })
  }
})

test('provider order holds across missing predecessors, PA, ties and unfamiliar codes', () => {
  const days = [
    ['6B1', '6B3', '6B8', 'ZZZ'],
    ['6B2', '6B3', '6PA', '6B6'],
    ['adv', '6B1', '6B2', '6B5', 'FLEX'],
    ['B5', 'PA', 'b10'], [], [],
  ].map(day => day.map(period => ({ ...science, period })))
  const matrix = rotationMatrix(entry({ ...cycle, days }), now)
  assert.deepEqual(matrix?.periods, [
    'adv', '6B1', '6B2', '6B3', '6B5', 'B5', '6PA', 'PA', '6B6', '6B8', 'b10', 'ZZZ', 'FLEX',
  ])
})
