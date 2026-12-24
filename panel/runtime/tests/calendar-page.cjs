'use strict'

const shift = (date, days) => new Date(Date.parse(date) + days * 864e5).toISOString().slice(0, 10)
const words = (date, options) => new Date(date).toLocaleString('en-US', { ...options, timeZone: 'UTC' })

/**
 * A calendar page as the gateway sends it, for made-up calendars: `start`, `end` and `calendars`, and what else differs.
 * An event is listed on each day it covers. `time` is the text in its cell, and `place` its place over the hours of a week.
 */
function calendarPage({ view = 'month', start, end, calendars, ...more }) {
  const days = []
  for (let date = start; date < end; date = shift(date, 1)) {
    const rows = calendars.flatMap(({ events }, from) => events.flatMap(({ start: first, end: last, time = '', place = [] }, index) =>
      first.slice(0, 10) <= date && (last.length === 10 ? last > date : last.slice(0, 10) >= date) ? [[from, index, time, ...place]] : []))
    days.push({ date, name: words(date, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' }), head: [words(date, { weekday: 'short' }), String(Number(date.slice(8)))], rows })
  }
  const at = view === 'month' ? days[Math.min(7, days.length - 1)].date.slice(0, 8) + '01' : start
  return { view, start, end, at, fresh: at, near: at, label: words(at, { month: 'long', year: 'numeric' }), today: at, days, calendars, ...more }
}

/** The hours of a week, each as when it starts and ends and its name. */
const hours = (first, last) => Array.from({ length: last - first }, (_, index) => {
  const at = first + index
  return [`${at}:00`.padStart(5, '0'), `${at + 1}:00`.padStart(5, '0'), `${at % 12 || 12} ${at < 12 ? 'AM' : 'PM'}`]
})

module.exports = { calendarPage, hours }
if (require.main === module) throw new Error('This file only helps other checks. It runs nothing by itself.')
