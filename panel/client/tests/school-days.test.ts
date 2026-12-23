import assert from 'node:assert/strict'
import test from 'node:test'
import { readSchool } from '../src/core/school-wire.ts'
import { readView } from '../src/core/view-model.ts'

// The gateway sends only whole, plain and bounded parts: gateway/tests/test_school_wire.py holds that contract.
const entry = { label: 'School', group: 'lunch', kind: 'sensor', state: 'Current menu', attributes: {} }
const read = (parts: object, changes = {}) => readSchool(readView('home', { menu: { ...entry, ...changes, ...parts } }).entries[0])

test('a sheet takes the parts of a school sensor as sent, and nothing else of the row', () => {
  const week = [{ date: '2026-12-15', title: 'North', text: 'Soup', status: 'normal', menuLines: 'Soup\nBread' }]
  const menus = { target: '2026-12-15', schools: [{ title: 'North', status: 'stale', days: [] }] }
  const lunch = read({ schoolDays: week, lunchMenus: menus, debug: 'internal' })
  assert.deepEqual([lunch.schoolDays, lunch.lunchMenus, lunch.scheduleGlance, lunch.scheduleCycle], [week, menus, undefined, undefined])
  assert.equal('debug' in lunch, false)
  const classes = [{ period: '1', name: 'English', icon: 'book', time: '8:20–9:15 AM', who: 'Mx. Alder · Room 7' }, { name: 'Art', icon: 'palette' }]
  const days = [{ date: '2026-12-15', title: 'Day 3', text: 'English, Art', note: 'Early release', status: 'partial', classes }]
  const glance = [{ date: '2026-12-15', day: 3, note: 'Early release', icons: ['palette'] }]
  const cycle = { status: 'normal', periods: 2, days: [[{ period: '2', name: 'Art', icon: 'palette' }], [], [], [], [], []] }
  const schedule = read({ schoolDays: days, scheduleGlance: glance, scheduleCycle: cycle, schoolUpdated: 'Updated 7:05 AM' }, { group: 'schedule' })
  assert.deepEqual([schedule.schoolDays, schedule.scheduleGlance, schedule.scheduleCycle, schedule.lunchMenus, schedule.schoolUpdated],
    [days, glance, cycle, undefined, 'Updated 7:05 AM'])
  assert.equal(schedule.state, entry.state)
})

test('only a Lunch or Schedule sensor has a sheet of school rows, and one without rows keeps its reading', () => {
  const schoolDays = [{ date: '2026-12-15', title: 'North', text: 'Soup', status: 'normal' }]
  assert.equal(read({ schoolDays }, { group: 'weather' }).schoolDays, undefined)
  assert.equal(read({ schoolDays }, { kind: 'input_text' }).schoolDays, undefined)
  assert.deepEqual([read({}).schoolDays, read({}).state], [undefined, entry.state])
})
