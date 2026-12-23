import type { Entry, Tone } from './view-model.ts'

/** A reading in the room header, in the gateway's words. A display only orders them. */
export interface GlanceItem {
  id: string
  text: string
  /** `warm` is a light that is on. */
  tone: Tone | 'warm'
  /** The Connect card's bold heading for this reading. */
  group?: string
  /** The same heading where it starts `text`, on the first reading shown of a group. */
  head?: string
}

/** Keep whole facts in gateway order. The shell carries the stale warning. */
export function roomGlance(entries: readonly Entry[]): GlanceItem[] {
  const selected = entries.filter(e => e.glanceOrder && e.raw?.glance)
  if (selected.length) {
    selected.sort((a, b) => Number(a.glanceOrder) - Number(b.glanceOrder))
    let last: string | undefined
    return selected.map((entry) => {
      const item: GlanceItem = { id: 'fact-' + entry.key, ...entry.raw!.glance as Omit<GlanceItem, 'id'> }
      if (item.group === last || item.tone === 'na') return item
      const head = last = item.group
      return { ...item, head, text: `${head} ${item.text}` }
    })
  }
  // Only Front Yard has no facts of its own. It counts its lights, without those this display hides.
  const lights = entries.filter(e => e.kind === 'light')
  if (!lights.length) return []
  const on = lights.filter(e => e.state === 'on').length
  const unknown = lights.length - on - lights.filter(e => e.state === 'off').length
  const noun = lights.length > 1 ? 'lights' : 'light'
  return [{
    id: 'lights',
    text: unknown === lights.length ? `${unknown} ${noun} unknown` : `${on} of ${lights.length} ${noun} on` + (unknown ? `, ${unknown} unknown` : ''),
    tone: on ? 'on' : unknown ? 'na' : 'idle',
  }]
}
