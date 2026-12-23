/**
 * Everyday layout and per-display ordering. A slot is a fixed place on Home
 * with a fixed size. Slot IDs are the gateway's stable group IDs: they never
 * derive from a label, a position or a component filename, and they key both
 * the mounted card and the stored preference. The order says which group sits
 * in which movable place; a swap never resizes a place.
 */
export interface SlotDefinition {
  /** Stable group ID. */
  id: string
  label: string
}

/**
 * How much room a place gives the card in it. The fit belongs to the place,
 * never to the group: a swapped card takes the fit of the place it lands in.
 */
export type PlaceFit = 'lead' | 'regular' | 'snug' | 'compact' | 'half' | 'portrait'

export interface PlaceDefinition {
  /** Home column, 1 to 4, left to right. */
  column: 1 | 2 | 3 | 4
  fit: PlaceFit
}

export interface LayoutDefinition {
  id: string
  version: number
  /** Movable groups, in default order. Place `n` on Home shows the `n`th of the order. */
  slots: readonly SlotDefinition[]
  /** Groups that always keep their place and are never part of the order. */
  fixed: readonly SlotDefinition[]
  /** Movable places by index, in reading order: down each column, columns left to right. */
  places: readonly PlaceDefinition[]
  /** The column and fit shared by the fixed groups, which follow the movable places of that column. */
  keep: PlaceDefinition
}

/** A group is called as its ID, unless its slot says otherwise. */
const named = (...names: (string | SlotDefinition)[]) => names.map((name) => typeof name === 'string' ? { id: name.toLowerCase(), label: name } : name)

/**
 * UniFi Connect Home. The first column holds weather, music and notifications.
 * The second holds the compact garage row, locks and cameras side by side, climate,
 * then the fixed timers, lunch and schedule. The third holds the board, the calendar
 * and movies. The fourth holds the portrait photo above the health checks.
 */
export const EVERYDAY_LAYOUT: LayoutDefinition = {
  id: 'everyday',
  version: 6,
  slots: named('Weather', 'Music', 'Notifications', 'Garage', 'Locks', 'Cameras', 'Climate', { id: 'board', label: 'Vestaboard' }, 'Calendar', 'Movies', 'Photos', 'Health'),
  fixed: named('Timers', 'Lunch', 'Schedule'),
  places: ([
    [1, 'lead'], [1, 'regular'], [1, 'regular'],
    [2, 'compact'], [2, 'half'], [2, 'half'], [2, 'compact'],
    [3, 'regular'], [3, 'regular'], [3, 'regular'],
    [4, 'portrait'], [4, 'regular'],
  ] as const).map(([column, fit]) => ({ column, fit })),
  keep: { column: 2, fit: 'snug' },
}

/** The name of each group with a place on Home, by its ID. */
export const LABELS: ReadonlyMap<string, string> = new Map([...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].map(({ id, label }) => [id, label]))

/** Movable places that come before the fixed groups in reading order: the first two columns. */
export function leadingPlaces(layout: LayoutDefinition): number {
  const next = layout.places.findIndex((place) => place.column > layout.keep.column)
  return next < 0 ? layout.places.length : next
}

export interface StorageLike {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
  removeItem(key: string): void
}

export const STORAGE_FORMAT = 1

export function layoutKey(displayId: string, layoutId: string): string {
  return `panel.layout.${displayId}.${layoutId}`
}

/**
 * Keeps the saved order for eligible IDs, discards duplicates and unknown IDs,
 * then appends newly eligible default slots in default order.
 */
export function resolveOrder(defaultIds: readonly string[], saved: unknown): string[] {
  const eligible = new Set(defaultIds)
  const order: string[] = []
  if (Array.isArray(saved)) {
    for (const id of saved) {
      if (typeof id === 'string' && eligible.delete(id)) order.push(id)
    }
  }
  for (const id of defaultIds) if (eligible.has(id)) order.push(id)
  return order
}

export function defaultIds(layout: LayoutDefinition): string[] {
  return layout.slots.map((slot) => slot.id)
}

// Undo could save a factory order as an override. Only exact, unversioned
// defaults migrate. Version 4 already matches the UniFi Connect order.
function oldDefault(order: unknown): boolean {
  return Array.isArray(order) && [
    'notifications weather countdown calendar music movies photos garage locks climate cameras health board',
    'weather calendar notifications cameras garage locks music movies climate photos health board',
    'weather notifications health garage locks cameras climate board calendar movies photos music',
  ].includes(order.join(' '))
}

/** Missing, unreadable or wrongly shaped preferences load the default. */
export function loadOrder(storage: StorageLike | null, displayId: string, layout: LayoutDefinition): string[] {
  let saved: unknown = null
  try {
    const text = storage?.getItem(layoutKey(displayId, layout.id))
    const parsed: unknown = text ? JSON.parse(text) : null
    if (typeof parsed === 'object' && parsed !== null && 'v' in parsed && parsed.v === STORAGE_FORMAT && 'order' in parsed) {
      if (layout.id === EVERYDAY_LAYOUT.id && !('layout' in parsed) && oldDefault(parsed.order)) return defaultIds(layout)
      saved = parsed.order
    }
  } catch {
    saved = null
  }
  return resolveOrder(defaultIds(layout), saved)
}
