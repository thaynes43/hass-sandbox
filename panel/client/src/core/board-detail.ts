import { isModel } from './protocol.ts'
import { boardSleep, span, type Entry } from './view-model.ts'

interface Slot { source: string; at?: number; zone?: string }
interface Status { source?: string; expires?: number; sleeping?: boolean; wake?: string; sequence?: Slot[]; scheduled?: Slot[] }

/** A list that is none is not reported, and a row that is none is left out. */
const slots = (list?: Slot[]) => Array.isArray(list) ? list.filter((slot) => isModel(slot)) : undefined

const homeTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit',
})

/**
 * What the controller says of itself, with its times in milliseconds. The gateway sends only its own
 * labels for a source, the two known zones and real times: the original automation records never enter the view.
 */
export function boardDetail(raw: unknown) {
  const status = (raw as { boardStatus?: Status } | null | undefined)?.boardStatus ?? {}
  return {
    source: status.source,
    expires: (status.expires ?? 0) * 1000,
    sleep: boardSleep({ ...status }),
    sequence: slots(status.sequence)?.map(({ source, zone, at = 0 }) => ({ source, at: at * 1000, zone: zone === 'fallback' ? 'Fallback' : 'Pending' })),
    scheduled: slots(status.scheduled)?.map(({ source, at = 0 }) => ({ source, at: at * 1000, zone: '' })).sort((a, b) => a.at - b.at),
  }
}

export function boardTime(at: number, now: number, offline: boolean, estimate = false) {
  // None was sent, or a number no calendar reaches.
  if (!new Date(at).getTime()) return ''
  if (estimate && !offline && at <= now) return 'Estimate passed'
  const count = offline ? '' : at > now ? ' · ' + span(at - now) + ' left' : ' · Expired'
  return (estimate ? 'Est. ' : '') + homeTime.format(at) + count
}

/** The board's sources for More info, in words. A bare "ok" or a time under the board's name says nothing. */
export const boardFact = (entry: Entry): Entry => entry.kind === 'image' ? { ...entry, label: 'Last changed' } : entry.kind !== 'sensor' ? entry
  : { ...entry, label: 'Board connection', state: entry.state === 'ok' ? 'working' : entry.state }
