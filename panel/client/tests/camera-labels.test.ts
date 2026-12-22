import assert from 'node:assert/strict'
import test from 'node:test'
import { cameraLabels } from '../src/core/camera-labels.ts'

function labels(...names: string[]) {
  const entries = names.map((label, index) => ({ key: 'cam_' + index, label }))
  const display = cameraLabels(entries)
  return entries.map(entry => display.get(entry.key))
}

test('camera names drop channel metadata and known hardware suffixes', () => {
  assert.deepEqual(labels(
    'G4 Doorbell Pro PoE High resolution channel',
    'West G6 Pro Bullet Medium resolution channel',
    'East Gate G5 Dome Medium resolution channel',
    'North Hall - G6 Instant - low resolution channel',
    'Upper Deck AI Pro MEDIUM RESOLUTION CHANNEL',
    'Dock G6 Pro Medium resolution channel',
  ), ['Doorbell', 'West', 'East Gate', 'North Hall', 'Upper Deck', 'Dock'])
})

test('only ambiguous locations need a camera type, model or slot number', () => {
  assert.deepEqual(labels(
    'Court AI Turret Medium resolution channel',
    'Court G6 PTZ Medium resolution channel',
    'Ramp G5 Pro High resolution channel',
    'Ramp G6 Pro High resolution channel',
    'Lobby G5 Dome Low resolution channel',
    'Lobby G5 Dome High resolution channel',
  ), ['Court Turret', 'Court PTZ', 'Ramp G5 Pro', 'Ramp G6 Pro', 'Lobby #5', 'Lobby #6'])
  assert.deepEqual(labels('Bay', 'Bay', 'Bay #1'), ['Bay #2', 'Bay #3', 'Bay #1'])
})

test('preserve custom names, unknown models, internal words and meaningful numbers', () => {
  assert.deepEqual(labels('Camera 1', 'High Street', 'G5 Dome', 'Gate Q9 Pro', '  Café    2  ', 'High resolution channel'),
    ['Camera 1', 'High Street', 'G5 Dome', 'Gate Q9 Pro', 'Café 2', 'Camera'])
})
