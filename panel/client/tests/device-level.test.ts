import assert from 'node:assert/strict'
import test from 'node:test'
import type { Entry } from '../src/core/view-model.ts'
import { tileLevel } from '../src/views/device-level.ts'

const shade: Entry = { key: 'k', label: 'Shade', group: 'covers', kind: 'cover', state: 'open', attributes: { current_position: 13, device_class: 'shade' } }

test('shade fill measures percent open, including intermediate and grouped positions', () => {
  assert.equal(tileLevel(shade), 13)
  assert.equal(tileLevel({ ...shade, attributes: { current_position: 100 } }), 100)
  assert.equal(tileLevel({ ...shade, state: 'closed', attributes: { current_position: 0 } }), 0)
  for (const state of ['opening', 'closing']) {
    assert.equal(tileLevel({ ...shade, state, attributes: { current_position: '62' } }), 62)
  }
})

test('shade fill ignores retained, missing or invalid positions and unrelated covers', () => {
  for (const state of ['closed', 'unknown', 'unavailable', 'jammed', null]) assert.equal(tileLevel({ ...shade, state }), null)
  assert.equal(tileLevel({ ...shade, attributes: {} }), null)
  for (const current_position of [-1, 101, '13%', '', true, NaN, Infinity]) {
    assert.equal(tileLevel({ ...shade, attributes: { current_position } }), null)
  }
  for (const device_class of ['garage', 'gate', 'door']) {
    assert.equal(tileLevel({ ...shade, attributes: { current_position: 80, device_class } }), null)
  }
  assert.equal(tileLevel({ ...shade, group: 'garage' }), null)
})
