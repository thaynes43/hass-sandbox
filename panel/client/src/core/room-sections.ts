import { ROOM_GROUPS, type Entry, type ViewData } from './view-model.ts'
import type { RoomSection } from './room-order.ts'

/** A room with no matched cards keeps its ordinary groups, including the yard map. */
export function roomLayout(view: ViewData, grants?: readonly string[]): RoomSection<Entry>[] {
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
  // Bring granted shade shortcuts out of Arrange. Saved visibility still wins.
  for (const [id, label] of [['readings', 'Other readings'], ['scenes', 'Scenes']]) {
    const entries = view.entries.filter(e => !e.roomOrder && (e.group === 'scenes') === (id === 'scenes'))
    if (entries.length) result.push({
      id, label, entries,
      hiddenByDefault: entries.filter(e =>
        id !== 'scenes' || e.kind !== 'scene' || !grants?.includes(e.key + '.activate')).map(e => e.key),
      summaryKeys: entries.filter(e => e.glanceOrder && e.glanceLabel).map(e => e.key),
    })
  }
  return result
}
