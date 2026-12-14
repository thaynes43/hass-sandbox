import assert from 'node:assert/strict'
import test from 'node:test'
import { measureFirstTap } from './first-tap.mjs'

const report = {
  evidence: 'lan-loopback-first-tap',
  chromiumMajor: 134,
  cpuThrottle: 6,
  coldMs: 3000,
  warmMs: 1500,
}

test('R8 accepts both inclusive limits and preserves the measured durations', () => {
  assert.deepEqual(measureFirstTap(report), {
    metrics: { coldMs: 3000, warmMs: 1500 },
    failures: [],
  })
  assert.deepEqual(measureFirstTap({ ...report, coldMs: 0, warmMs: 0 }).failures, [])
})

test('R8 rejects each elapsed time independently when missing, invalid or over its limit', () => {
  assert.equal(measureFirstTap().failures.length, 4)
  for (const key of ['coldMs', 'warmMs']) {
    for (const value of [undefined, null, String(report[key]), NaN, Infinity, -Infinity, -0.001]) {
      assert.deepEqual(measureFirstTap({ ...report, [key]: value }).failures, [`R8 ${key} is missing or invalid`])
    }
    assert.deepEqual(measureFirstTap({ ...report, [key]: report[key] + 0.001 }).failures, [
      `R8 ${key} exceeded ${report[key]} ms`,
    ])
  }
})

test('R8 rejects mislabelled evidence, the wrong Chromium major and wrong throttling', () => {
  for (const fields of [
    { evidence: undefined },
    { evidence: 'integrated-fixture' },
    { chromiumMajor: 135 },
    { chromiumMajor: '134' },
    { cpuThrottle: 1 },
    { cpuThrottle: '6' },
  ]) {
    assert.equal(measureFirstTap({ ...report, ...fields }).failures.length, 1)
  }
})
