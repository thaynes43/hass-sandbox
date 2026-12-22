import { isModel } from './protocol.ts'
import { span } from './view-model.ts'

// Only these gateway labels describe Board sources. The names and extra
// fields in the original automation records never enter the view.
const names = new Set([
  'Manual', 'External', 'Calendar clock', 'Message library', 'Art library',
  'AI art', 'AI message', 'Family calendar', 'Hot tub maintenance', 'Holidays',
  'Weather', 'Other source', 'Other automation',
])

function source(value: unknown) {
  return typeof value === 'string' && names.has(value) ? value : undefined
}

function timestamp(value: unknown) {
  return typeof value === 'number' && Number.isInteger(value) && value >= 946684800 && value < 4102444800
    ? value * 1000 : 0
}

interface Slot { source: string; at: number; zone: string }

function rows(raw: unknown, queued: boolean) {
  if (!Array.isArray(raw) || raw.length > 32) return
  const result: Slot[] = []
  for (const row of raw) {
    if (!isModel(row)) return
    const name = source(row.source)
    const at = timestamp(row.at)
    const zone = row.zone === 'fallback' ? 'Fallback' : row.zone === 'pending' ? 'Pending' : ''
    if (!name || (queued ? !zone : !at)) return
    result.push({ source: name, at, zone: queued ? zone : '' })
  }
  return queued ? result : result.sort((a, b) => a.at - b.at)
}

const homeTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
})

export function boardDetail(raw: unknown) {
  const data = isModel(raw) && raw.kind === 'sensor' && raw.group === 'board' && raw.state === 'ok' &&
    isModel(raw.boardStatus) ? raw.boardStatus : {}
  const wake = data.wake
  return {
    source: source(data.source),
    expires: timestamp(data.expires),
    sleep: data.sleeping === true ? 'Sleeping' +
      (typeof wake === 'string' && /^(?:1[0-2]|[1-9]):[0-5]\d [AP]M$/.test(wake) ? ' until ' + wake : '') : '',
    sequence: rows(data.sequence, true),
    scheduled: rows(data.scheduled, false),
  }
}

export function boardTime(at: number, now: number, offline: boolean, estimate = false) {
  if (!at) return ''
  if (estimate && !offline && at <= now) return 'Estimate passed'
  const count = offline ? '' : at > now ? ' · ' + span(at - now) + ' left' : ' · Expired'
  return (estimate ? 'Est. ' : '') + homeTime.format(at) + count
}
