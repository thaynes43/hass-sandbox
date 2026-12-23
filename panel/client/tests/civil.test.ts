import assert from 'node:assert/strict'
import { env } from 'node:process'
import test from 'node:test'
import { civilToday, HOME_ZONE, wall } from '../src/core/civil.ts'

/** The household's clock put together from the formatter's own parts, without reading its text back. */
const parts = new Intl.DateTimeFormat('en-US', {
  timeZone: HOME_ZONE, year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric', hourCycle: 'h23',
})
function clock(at: number): number {
  const read = Object.fromEntries(parts.formatToParts(at).map(({ type, value }) => [type, Number(value)]))
  return Date.UTC(read.year, read.month - 1, read.day, read.hour, read.minute, read.second)
}

test('the household clock is right at every hour, through both clock changes and in any time zone', () => {
  const times: number[] = []
  // Every ten minutes of the days around both changes of 2031, then a moment of every ninth day of the century.
  for (const day of [Date.UTC(2031, 2, 8), Date.UTC(2031, 10, 1)]) for (let step = 0; step < 432; step += 1) times.push(day + step * 600_000)
  for (let at = Date.UTC(2000, 0, 1); at < Date.UTC(2100, 0, 1); at += 9.37 * 86_400_000) times.push(Math.floor(at / 1000) * 1000)
  const previousZone = env.TZ
  try {
    for (const zone of ['America/New_York', 'UTC', 'Asia/Tokyo']) {
      env.TZ = zone
      for (const at of times) assert.equal(wall(at), clock(at), `${zone} ${new Date(at).toISOString()}`)
    }
  } finally {
    if (previousZone === undefined) delete env.TZ
    else env.TZ = previousZone
  }
  // One hour is skipped in March and one is repeated in November.
  assert.equal(new Date(wall(Date.parse('2031-03-09T07:00:00Z'))).toISOString(), '2031-03-09T03:00:00.000Z')
  assert.equal(wall(Date.parse('2031-11-02T05:30:00Z')), wall(Date.parse('2031-11-02T06:30:00Z')))
})

test('today changes at midnight in the household, and an unusable clock has no today', () => {
  assert.equal(civilToday(Date.parse('2031-01-06T04:59:59Z')), '2031-01-05')
  assert.equal(civilToday(Date.parse('2031-01-06T05:00:00Z')), '2031-01-06')
  for (const clockless of [Number.NaN, Infinity, -Infinity, 8.64e15 + 1]) assert.equal(civilToday(clockless), null)
})
