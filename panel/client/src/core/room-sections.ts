import { ROOM_GROUPS, type Entry, type ViewData } from './view-model.ts'
import type { RoomSection } from './room-order.ts'
import { isModel, type Model } from './protocol.ts'

const PRESETS = ['tilt_open', 'open', 'privacy', 'close'] as const
/** A scene that belongs to a shade, shown as a button on the shade's own tile. */
export interface Preset { entry: Entry; button: typeof PRESETS[number] }

/**
 * The buttons of each shade, by its key and in the original's order. The
 * gateway names the shade. The fields are read here from the message itself,
 * because only a room has them and Home loads the parser.
 */
export function shadePresets(view: ViewData, model?: Model | null): Map<string, Preset[]> {
  const found = new Map<string, (Preset & { order: number })[]>()
  for (const entry of view.entries) {
    const raw = model?.[entry.key]
    if (entry.kind !== 'scene' || !isModel(raw) || typeof raw.shadeOrder !== 'number') continue
    const shade = view.entries.find(e => e.key === raw.shade && e.kind === 'cover' && e.roomOrder)
    const button = PRESETS.find(name => name === raw.shadeAction)
    if (shade && button) found.set(shade.key, [...found.get(shade.key) ?? [], { entry, button, order: raw.shadeOrder }])
  }
  for (const list of found.values()) list.sort((a, b) => a.order - b.order)
  return found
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
    id: label ? 'area' + i : 'overview', label: label || 'Overview', entries,
  }))
  // A scene that sits on its shade's tile is not an item of its own. Bring any
  // other granted one out of Arrange. Saved visibility still wins.
  const placed = new Set(Array.from(presets?.values() ?? [], list => list.map(p => p.entry.key)).flat())
  for (const [id, label] of [['readings', 'Other readings'], ['scenes', 'Scenes']]) {
    const entries = view.entries.filter(e => !e.roomOrder && !placed.has(e.key) && (e.group === 'scenes') === (id === 'scenes'))
    if (entries.length) result.push({
      id, label, entries,
      hiddenByDefault: entries.filter(e =>
        id !== 'scenes' || e.kind !== 'scene' || !grants?.includes(e.key + '.activate')).map(e => e.key),
      summaryKeys: entries.filter(e => e.glanceOrder && e.glanceLabel).map(e => e.key),
    })
  }
  return result
}
