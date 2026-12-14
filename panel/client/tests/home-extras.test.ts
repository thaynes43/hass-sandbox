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
