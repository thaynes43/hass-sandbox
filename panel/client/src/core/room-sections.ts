import type { Entry, ViewData } from './view-model.ts'
import type { RoomSection } from './room-order.ts'

/** The headings of a room that has no card of its own order, with the group each one lists. */
export const ROOM_GROUPS: readonly (readonly [id: string, label: string])[] = [
  ['lights', 'Lights'],
  ['switches', 'Switches'],
  ['climate', 'Climate'],
  ['sensors', 'Sensors'],
  ['covers', 'Covers'],
  ['media', 'Media'],
  ['doors', 'Doors'],
  ['fans', 'Fans'],
  ['scenes', 'Scenes'],
]

const PRESETS = ['tilt_open', 'open', 'privacy', 'close'] as const
/** A scene that belongs to a shade, shown as a button on the shade's own tile. */
export interface Preset { entry: Entry; button: typeof PRESETS[number] }

/**
 * The buttons of each shade, by its key and in the original's order. The
 * gateway names the shade.
 */
export function shadePresets(view: ViewData): Map<string, Preset[]> {
  const order = (entry: Entry) => Number(entry.raw?.shadeOrder)
  const found = new Map<string, Preset[]>()
  for (const entry of view.entries.filter(e => e.kind === 'scene' && order(e)).sort((a, b) => order(a) - order(b))) {
    const shade = view.entries.find(e => e.key === entry.raw?.shade && e.kind === 'cover' && e.roomOrder)
    const button = PRESETS.find(name => name === entry.raw?.shadeAction)
    if (shade && button) found.set(shade.key, [...found.get(shade.key) ?? [], { entry, button }])
  }
  return found
}

const headed = (entries: readonly Entry[]) => entries.filter(e => e.glanceOrder && e.glanceLabel).map(e => e.key)

/** The readings above the cards. Like the original's, they stay when a tile of the same device is hidden. */
export function roomFacts(entries: readonly Entry[], muted: readonly string[] = []): Entry[] {
  const keys = new Set(headed(entries).filter(key => !muted.includes(key)))
  return entries.filter(e => keys.has(e.key))
}

/** A room with no matched cards keeps its ordinary groups, including the yard map. */
export function roomLayout(view: ViewData, grants?: readonly string[], presets?: ReadonlyMap<string, readonly Preset[]>): RoomSection<Entry>[] {
  const cards = view.entries.filter(e => e.roomOrder).sort((a, b) => a.roomOrder! - b.roomOrder!)
  if (!cards.length) {
    return ROOM_GROUPS.flatMap(([id, label]) => {
      const entries = view.byGroup[id]
      if (!entries?.length) return []
      return [{ id, label, entries: entries.some(e => e.yard)
        ? [...entries].sort((a, b) => (a.yard ?? Infinity) - (b.yard ?? Infinity)) : entries }]
    })
  }
  const groups = new Map<string, Entry[]>()
  for (const card of cards) {
    const section = card.roomSection ?? ''
    const entries = groups.get(section) ?? []
    entries.push(card)
    groups.set(section, entries)
  }
  const result: RoomSection<Entry>[] = Array.from(groups, ([label, entries], i) => ({
    id: label ? 'area' + i : 'overview', label: label || 'Overview', entries, summaryKeys: headed(entries),
  }))
  // A scene that sits on its shade's tile is not an item of its own. Bring any
  // other granted one out of Arrange. Saved visibility still wins.
  const placed = new Set([...presets?.values() ?? []].flat().map(p => p.entry.key))
  for (const [id, label] of [['readings', 'Other readings'], ['scenes', 'Scenes']]) {
    const entries = view.entries.filter(e => !e.roomOrder && !placed.has(e.key) && (e.group === 'scenes') === (id === 'scenes'))
    if (entries.length) result.push({
      id, label, entries,
      hiddenByDefault: entries.filter(e =>
        id !== 'scenes' || e.kind !== 'scene' || !grants?.includes(e.key + '.activate')).map(e => e.key),
      summaryKeys: headed(entries),
    })
  }
  return result
}
