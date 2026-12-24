import type { Entry, ViewData } from './view-model.ts'
import type { RoomSection } from './room-order.ts'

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

const KINDS = ['lights', 'switches', 'climate', 'sensors', 'covers', 'media', 'doors', 'fans', 'scenes']

/** The gateway names the headings and the order of a room. What it leaves out there can be brought out in Arrange.
 *  A room for which it names none, as the Front Yard, has a heading for each kind and the order of the yard's map. */
export function roomLayout(view: ViewData, grants?: readonly string[], presets?: ReadonlyMap<string, readonly Preset[]>): RoomSection<Entry>[] {
  let cards = view.entries.filter(e => e.roomOrder).sort((a, b) => a.roomOrder! - b.roomOrder!)
  if (!cards.length) cards = KINDS.flatMap(kind => [...view.byGroup[kind] ?? []].sort((a, b) => (a.yard ?? 99) - (b.yard ?? 99)))
  const groups = new Map<string, Entry[]>()
  for (const card of cards) {
    const section = card.roomOrder ? card.roomSection ?? '' : card.group[0].toUpperCase() + card.group.slice(1)
    const entries = groups.get(section) ?? []
    entries.push(card)
    groups.set(section, entries)
  }
  const result: RoomSection<Entry>[] = Array.from(groups, ([label, entries], i) => ({
    id: !label ? 'overview' : entries[0].roomOrder ? 'area' + i : entries[0].group, label: label || 'Overview', entries, summaryKeys: headed(entries),
  }))
  // A scene that sits on its shade's tile is not an item of its own. Bring any
  // other granted one out of Arrange. Saved visibility still wins.
  const placed = new Set([...presets?.values() ?? []].flat().map(p => p.entry.key))
  for (const [id, label] of [['readings', 'Other readings'], ['scenes', 'Scenes']]) {
    const entries = view.entries.filter(e => !cards.includes(e) && !placed.has(e.key) && (e.group === 'scenes') === (id === 'scenes'))
    if (entries.length) result.push({
      id, label, entries,
      hiddenByDefault: entries.filter(e =>
        id !== 'scenes' || e.kind !== 'scene' || !grants?.includes(e.key + '.activate')).map(e => e.key),
      summaryKeys: headed(entries),
    })
  }
  return result
}
