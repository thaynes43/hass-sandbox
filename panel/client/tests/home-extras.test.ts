import assert from 'node:assert/strict'
import test from 'node:test'
import { parseEntry } from '../src/core/view-model.ts'

const day = { date: '2026-12-14', condition: 'sunny', low: null, high: 32, precipitation: 0 }
const note = { text: 'Plain text', active: true }
const read = (group: string, kind: string, extra: Record<string, unknown>) =>
  parseEntry('test', { label: 'Test', group, kind, state: 'ok', attributes: {}, ...extra }, new Set([group]))

test('only matching readings acquire approved detail fields', () => {
  const extras = { forecast: [{ ...day, location: 'x' }], notices: [{ ...note, icon: 'x' }], timerSlot: 1 }
  assert.deepEqual(read('weather', 'weather', extras)?.forecast, [day])
  assert.deepEqual(read('notifications', 'sensor', extras)?.notices, [note])
  assert.equal(read('timers', 'input_boolean', extras)?.timerSlot, 1)
  assert.deepEqual(read('weather', 'sensor', extras), read('weather', 'sensor', {}))
  assert.equal(read('timers', 'timer', { timerSlot: 4 })?.timerSlot, undefined)
  assert.equal(read('weather', 'weather', { ...extras, state: null })?.forecast, undefined)
  assert.equal(read('notifications', 'sensor', { ...extras, state: null })?.notices, undefined)
})

test('bad optional lists fall back to the original reading', () => {
  for (const forecast of [[day, day], [{ ...day, date: '2026-02-29' }], [{ ...day, high: false }],
    [{ ...day, condition: 'fake' }], [{ ...day, precipitation: 101 }], Array(8).fill(day)]) {
    assert.deepEqual(read('weather', 'weather', { forecast }), read('weather', 'weather', {}))
  }
  for (const notices of [[note, note], [{ ...note, text: ' '.repeat(10) }], [{ ...note, text: 'a'.repeat(513) }],
    [{ ...note, active: 1 }], Array(33).fill({ ...note, active: false })]) {
    assert.deepEqual(read('notifications', 'sensor', { notices }), read('notifications', 'sensor', {}))
  }
})

test('the pause flag is read only as a true boolean beside a valid notification list', () => {
  const paused = read('notifications', 'sensor', { notices: [note], notificationPaused: true })
  assert.equal(paused?.notificationPaused, true)
  assert.deepEqual(paused?.notices, [note])
  for (const flag of [false, 'true', 1, null, {}, [true]]) {
    assert.deepEqual(read('notifications', 'sensor', { notices: [note], notificationPaused: flag }), read('notifications', 'sensor', { notices: [note] }))
  }
  // Without a valid list the flag is dropped, and no other reading takes it.
  for (const extra of [{}, { notices: [] }, { notices: [note, note] }, { notices: [note], state: null }]) {
    assert.equal(read('notifications', 'sensor', { ...extra, notificationPaused: true })?.notificationPaused, undefined)
  }
  assert.equal(read('notifications', 'binary_sensor', { notices: [note], notificationPaused: true })?.notificationPaused, undefined)
  assert.equal(read('weather', 'sensor', { notices: [note], notificationPaused: true })?.notificationPaused, undefined)
})
