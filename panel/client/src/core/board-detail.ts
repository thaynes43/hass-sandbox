import type { Model } from './protocol.ts'
import { boardSleep, span, type Entry } from './view-model.ts'

interface Slot { source: string; at?: number; zone?: string }

const homeTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
})

/**
 * What the controller says of itself, with its times in milliseconds. The gateway sends only its own
 * labels for a source, the two known zones and real times: the original automation records never enter the view.
 */
export function boardDetail(status: Model = {}) {
  const { source, expires = 0, sequence, scheduled } = status as { source?: string; expires?: number; sequence?: Slot[]; scheduled?: Slot[] }
  return {
    source,
    expires: expires * 1000,
    sleep: boardSleep(status),
    sequence: sequence?.map(({ source, zone, at = 0 }) => ({ source, at: at * 1000, zone: zone === 'fallback' ? 'Fallback' : 'Pending' })),
    scheduled: scheduled?.map(({ source, at = 0 }) => ({ source, at: at * 1000, zone: '' })).sort((a, b) => a.at - b.at),
  }
}

export function boardTime(at: number, now: number, offline: boolean, estimate = false) {
  if (!at) return ''
  if (estimate && !offline && at <= now) return 'Estimate passed'
  const count = offline ? '' : at > now ? ' · ' + span(at - now) + ' left' : ' · Expired'
  return (estimate ? 'Est. ' : '') + homeTime.format(at) + count
}

/** The board's sources for More info, in words. A bare "ok" or a time under the board's name says nothing. */
export const boardFact = (entry: Entry): Entry => entry.kind === 'image' ? { ...entry, label: 'Last changed' } : entry.kind !== 'sensor' ? entry
  : { ...entry, label: 'Board connection', state: entry.state === 'ok' ? 'working' : entry.state }
