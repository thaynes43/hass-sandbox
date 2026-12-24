import assert from 'node:assert/strict'
import test from 'node:test'
import { levelOf, levelText, type Entry } from '../src/core/view-model.ts'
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

test('one level for every kind of device, in whole percents', () => {
  const at = (kind: string, attributes: Entry['attributes'], state = 'on') => levelOf({ ...shade, kind, state, attributes })
  // Brightness has 255 steps, a volume goes up to 1, and everything else is a percentage already.
  assert.deepEqual([0, 1, 2, 128, 254, 255].map(brightness => at('light', { brightness })), [0, 1, 1, 50, 100, 100], 'a bulb that is on is never at 0')
  assert.deepEqual([0, 0.004, 0.005, 0.374, 1].map(volume_level => at('media_player', { volume_level }, 'playing')), [0, 0, 1, 37, 100])
  assert.deepEqual([at('fan', { percentage: 33 }), at('cover', { current_position: 12.6 }, 'open')], [33, 13])
  assert.equal(at('light', { brightness: 102 }, 'off'), 40, 'the last level of a light that is off')
  for (const value of [-1, 256, 'x', '', true, NaN]) assert.equal(at('light', { brightness: value }), null, String(value))
  assert.equal(at('media_player', { volume_level: 1.5 }, 'playing'), null)
  assert.deepEqual([at('switch', { brightness: 255 }), at('climate', {}, 'heat')], [null, null], 'nothing else has a level')
  assert.equal(levelOf({ ...shade, attributes: { humidity: 41.4 } }, 'humidity'), 41, 'another share, by its name')
  assert.deepEqual([levelText({ ...shade, kind: 'cover', attributes: { current_position: 12.6 } }), levelText({ ...shade, attributes: {} })], ['13%', ''])
})
