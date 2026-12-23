import assert from 'node:assert/strict'
import { test } from 'node:test'
import { sheetGesture } from '../src/core/sheet-gesture.ts'

const at = (x: number, y: number, time: number) => ({ x, y, time })

/** A finger along these points of [y, time], lifted at the last one or `rest` ms later. */
function pull(points: [y: number, time: number][], rest = 8, height = 1000) {
  const drag = sheetGesture()
  drag.begin(at(0, 0, 0))
  for (const [y, time] of points) drag.move(at(0, y, time))
  const [y, time] = points[points.length - 1]
  return drag.end(at(0, y, time + rest), height)
}
/** Every 16 ms from one point to the next, at an even speed. */
function glide(...path: [y: number, time: number][]): [number, number][] {
  const points: [number, number][] = []
  let [y, time] = [0, 0]
  for (const [toY, toTime] of path) {
    const from = time
    const start = y
    for (time += 16; time < toTime; time += 16) points.push([start + (toY - start) * (time - from) / (toTime - from), time])
    points.push([toY, toTime])
    y = toY
    time = toTime
  }
  return points
}

test('a tap and a trembling finger leave the sheet where it is', () => {
  const drag = sheetGesture()
  drag.begin(at(0, 0, 0))
  assert.equal(drag.move(at(2, 5, 100)), undefined)
  assert.equal(drag.end(at(2, 5, 110), 600), undefined)
  assert.equal(pull([[12, 30]]), undefined, 'a tap that rolls')
})

test('a downward swipe that has started closes, short or long, quick or slow', () => {
  for (const height of [600, 720, 1080]) {
    assert.ok(pull(glide([24, 40]), 8, height), 'a very short flick')
    assert.ok(pull(glide([60, 80]), 8, height), 'a flick')
    assert.ok(pull(glide([40, 600]), 8, height), 'a slow short drag that is still going down')
    assert.ok(pull(glide([180, 1800]), 8, height), 'a slow long drag')
    assert.ok(pull(glide([180, 400]), 900, height), 'a long drag that rests before the finger lifts')
    assert.ok(pull(glide([200, 300], [120, 500], [220, 700]), 8, height), 'down again after going back')
  }
})

test('the sheet returns from a drag that goes back, and from a finger that rests near the start', () => {
  for (const height of [600, 720, 1080]) {
    assert.equal(pull(glide([400, 500], [250, 700]), 8, height), undefined, 'back up from far down')
    assert.equal(pull(glide([400, 500], [250, 700]), 600, height), undefined, 'back up, then resting')
    assert.equal(pull(glide([200, 300], [180, 332]), 8, height), undefined, 'a quick turn just before it lifts')
    assert.equal(pull(glide([60, 200]), 300, height), undefined, 'at rest near the start')
    assert.equal(pull([...glide([50, 200]), [51, 300], [51, 400]], 8, height), undefined, 'at rest, trembling')
  }
  assert.ok(pull(glide([200, 300], [192, 600]), 200), 'a slip of a few pixels while it rests is not going back')
  assert.ok(pull(glide([200, 300], [192, 330])), 'nor is a finger that rolls as it lifts')
})

test('a finger that goes further to the side than down leaves the sheet', () => {
  const hook = (x: number, y: number) => {
    const drag = sheetGesture()
    drag.begin(at(0, 0, 0))
    assert.equal(drag.move(at(0, 20, 40)), 20, 'it has begun to move down')
    for (let step = 1; step <= 10; step++) drag.move(at(x * step / 10, 20 + (y - 20) * step / 10, 40 + step * 16))
    return drag.end(at(x, y, 208), 720)
  }
  for (const side of [-1, 1]) {
    assert.equal(hook(240 * side, 45), undefined, 'down a little, then along the header')
    assert.equal(hook(240 * side, 200), undefined, 'far down, but further to the side')
    assert.ok(hook(120 * side, 200), 'a slanted swipe down closes')
  }
})

test('the speed is that of the last moments, however the drag began', () => {
  const near = (value: number | undefined, expected: number) => assert.ok(value !== undefined && Math.abs(value - expected) < .1, value + ' is not about ' + expected)
  near(pull(glide([100, 200]))?.speed, .5)
  near(pull(glide([40, 1000], [240, 1100]))?.speed, 2)
  near(pull(glide([300, 150], [330, 450]))?.speed, .1)
  assert.equal(pull(glide([300, 150]), 200)?.speed, 0, 'a finger that rests has no speed left')
  near(pull([[90, 60]])?.speed, 1.5)
  assert.ok(Number.isFinite(pull([[90, 0]])?.speed), 'two events of one moment')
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
  assert.equal(drag.end(at(40, 270, 200), 1000)?.offset, 195)
})

test('an interrupted animation keeps its offset without counting it towards dismissal', () => {
  const drag = sheetGesture()
  drag.begin(at(0, 220, 0), 180)
  assert.equal(drag.move(at(0, 235, 100)), 195)
  assert.equal(drag.end(at(0, 235, 400), 600), undefined)
  drag.begin(at(0, 220, 0), 180)
  assert.equal(drag.move(at(0, 390, 100)), 350)
  assert.equal(drag.end(at(0, 390, 120), 600)?.offset, 350)
  assert.equal(drag.end(at(0, 390, 121), 600), undefined, 'one gesture closes once')
})
