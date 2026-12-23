import assert from 'node:assert/strict'
import { test } from 'node:test'
import { followed, graphed } from '../src/core/room-history.ts'
import type { Entry } from '../src/core/view-model.ts'

const device = (kind: string, unit?: string) => ({ key: 'k', kind, state: '1', label: 'Fixture', attributes: { unit_of_measurement: unit } }) as unknown as Entry

test('each power reading has a graph, and nothing else', () => {
  assert.deepEqual([device('sensor', 'W'), device('sensor', 'kW'), device('sensor', 'kWh'), device('sensor', '°F'), device('sensor'), device('light', 'W')].map(graphed),
    [true, true, false, false, false, false])
})

test('what keeps no history asks for none', () => {
  assert.deepEqual(['scene', 'camera', 'light', 'binary_sensor', 'lock', 'input_select'].map(kind => followed(device(kind))), [false, false, true, true, true, true])
})
