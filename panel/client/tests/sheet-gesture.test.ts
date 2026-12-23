import assert from 'node:assert/strict'
import { test } from 'node:test'
import { sheetGesture } from '../src/core/sheet-gesture.ts'

const at = (x: number, y: number, time: number) => ({ x, y, time })

test('taps and small downward drags return to the sheet', () => {
  const drag = sheetGesture()
  drag.begin(at(0, 0, 0))
  assert.equal(drag.move(at(2, 5, 100)), undefined)
  assert.equal(drag.end(at(2, 5, 110), 600), undefined)
  drag.begin(at(0, 0, 0))
  assert.equal(drag.move(at(2, 60, 500)), 60)
  assert.equal(drag.end(at(2, 60, 600), 600), undefined)
})

test('a deliberate downward drag closes both short and tall sheets', () => {
  for (const height of [480, 650, 1040]) {
    const drag = sheetGesture()
    drag.begin(at(0, 0, 10))
    assert.equal(drag.move(at(8, 180, 900)), 180)
    assert.equal(drag.end(at(8, 180, 1000), height), 180)
    assert.equal(drag.end(at(8, 180, 1001), height), undefined, 'one gesture closes once')
  }
})

test('a short quick downward flick closes; a paused or tiny flick does not', () => {
  const cases: [number, number, boolean][] = [[60, 80, true], [47, 20, false], [60, 510, false]]
  for (const [distance, elapsed, expected] of cases) {
    const drag = sheetGesture()
    drag.begin(at(0, 0, 0))
    drag.move(at(0, distance, elapsed))
    assert.equal(drag.end(at(0, distance, elapsed), 1000), expected ? distance : undefined)
  }
})

test('horizontal or upward intent yields permanently until a new press', () => {
  for (const [x, y] of [[30, 5], [5, -20]]) {
    const drag = sheetGesture()
    drag.begin(at(0, 0, 0))
    assert.equal(drag.move(at(x, y, 30)), undefined)
    assert.equal(drag.move(at(0, 200, 300)), undefined)
    assert.equal(drag.end(at(0, 200, 310), 500), undefined)
  }
})

test('cancellation discards movement and reversing the drag returns to rest', () => {
  const drag = sheetGesture()
  drag.begin(at(0, 0, 0))
  drag.move(at(0, 200, 200))
  drag.cancel()
  assert.equal(drag.end(at(0, 200, 210), 500), undefined)
  drag.begin(at(0, 0, 0))
  drag.move(at(0, 200, 200))
  assert.equal(drag.move(at(0, -10, 300)), 0)
  assert.equal(drag.end(at(0, -10, 310), 500), undefined)
  drag.begin(at(0, 0, 0))
  drag.move(at(0, 200, 200))
  assert.equal(drag.end(at(0, 0, 210), 500), undefined, 'release position wins over the last move')
})

test('a swipe exits from the release coordinate even when it differs from the last move', () => {
  const drag = sheetGesture()
  drag.begin(at(40, 75, 0))
  assert.equal(drag.move(at(40, 210, 150)), 135)
  assert.equal(drag.end(at(40, 270, 300), 1000), 195)
})

test('an interrupted animation keeps its offset without counting it towards dismissal', () => {
  const drag = sheetGesture()
  drag.begin(at(0, 220, 0), 180)
  assert.equal(drag.move(at(0, 245, 100)), 205)
  assert.equal(drag.end(at(0, 245, 120), 600), undefined)
  drag.begin(at(0, 220, 0), 180)
  assert.equal(drag.move(at(0, 410, 100)), 370)
  assert.equal(drag.end(at(0, 390, 120), 600), 350)
})
