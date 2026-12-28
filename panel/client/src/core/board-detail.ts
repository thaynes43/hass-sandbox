import { boardSleep, span, type Entry } from './view-model.ts'

interface Slot { source: string; at?: number; zone?: string }
/** A key as the gateway sends it: what it says, what it asks first, and what it does. Of those below the list the chosen card has what they do. */
type Key = [text: string, ask: string, does?: string | null]
/** What the program that keeps the board tells: why this card hangs there, what comes, and what can be done about it. */
export interface BoardPlan { why: string; tip?: string; keys: Key[]; rows: { id?: string; name: string; note: string; does?: (string | null)[] }[]; all: Key[] }
interface Status { source?: string; now?: string; plan?: BoardPlan; expires?: number; sleeping?: boolean; wake?: string; waits?: string; sequence?: Slot[]; scheduled?: Slot[] }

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
    /** The present card, until when, and what comes then, in one line. */
    now: status.now ?? status.source,
    plan: status.plan,
    expires: (status.expires ?? 0) * 1000,
    sleep: boardSleep({ ...status }),
    /** Why the frame does not hang on the board yet, and nothing once it does. */
    waits: status.waits,
    sequence: status.sequence?.map(({ source, zone, at = 0 }) => ({ source, at: at * 1000, zone: zone === 'fallback' ? 'Fallback' : 'Pending' })),
    scheduled: status.scheduled?.map(({ source, at = 0 }) => ({ source, at: at * 1000, zone: '' })).sort((a, b) => a.at - b.at),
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
export const boardFact = (entry: Entry): Entry => ({ ...entry, label: entry.kind === 'image' ? 'Last changed' : entry.kind === 'sensor' ? 'Board connection' : entry.label })
