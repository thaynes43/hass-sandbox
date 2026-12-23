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

/**
 * UniFi Connect Home. The first column holds weather, music and notifications.
 * The second holds the compact garage row, locks and cameras side by side, climate,
 * then the fixed timers, lunch and schedule. The third holds the board, the calendar
 * and movies. The fourth holds the portrait photo above the health checks.
 */
export const EVERYDAY_LAYOUT: LayoutDefinition = {
  id: 'everyday',
  version: 6,
  slots: [
    { id: 'weather', label: 'Weather' },
    { id: 'music', label: 'Music' },
    { id: 'notifications', label: 'Notifications' },
    { id: 'garage', label: 'Garage' },
    { id: 'locks', label: 'Locks' },
    { id: 'cameras', label: 'Cameras' },
    { id: 'climate', label: 'Climate' },
    { id: 'board', label: 'Vestaboard' },
    { id: 'calendar', label: 'Calendar' },
    { id: 'movies', label: 'Movies' },
    { id: 'photos', label: 'Photos' },
    { id: 'health', label: 'Health' },
  ],
  fixed: [
    { id: 'timers', label: 'Timers' },
    { id: 'lunch', label: 'Lunch' },
    { id: 'schedule', label: 'Schedule' },
  ],
  places: [
    { column: 1, fit: 'lead' },
    { column: 1, fit: 'regular' },
    { column: 1, fit: 'regular' },
    { column: 2, fit: 'compact' },
    { column: 2, fit: 'half' },
    { column: 2, fit: 'half' },
    { column: 2, fit: 'compact' },
    { column: 3, fit: 'regular' },
    { column: 3, fit: 'regular' },
    { column: 3, fit: 'regular' },
    { column: 4, fit: 'portrait' },
    { column: 4, fit: 'regular' },
  ],
  keep: { column: 2, fit: 'snug' },
}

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

const STORAGE_FORMAT = 1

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

function defaultIds(layout: LayoutDefinition): string[] {
  return layout.slots.map((slot) => slot.id)
}

// Undo could save a factory order as an override. Only exact, unversioned
// defaults migrate. Version 4 already matches the UniFi Connect order.
function oldDefault(order: unknown): boolean {
  return Array.isArray(order) && [
    'notifications weather countdown calendar music movies photos garage locks climate cameras health board',
    'weather calendar notifications cameras garage locks music movies climate photos health board',
    'weather notifications health garage locks cameras climate board calendar movies photos music',
  ].some((previous) => {
    const ids = previous.split(' ')
    return ids.length === order.length && ids.every((id, index) => id === order[index])
  })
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

/** Saves this display's order. The theme is kept apart, under its own key (theme.ts). */
export function saveOrder(
  storage: StorageLike | null,
  displayId: string,
  layout: LayoutDefinition,
  order: readonly string[],
): boolean {
  try {
    if (!storage) return false
    const clean = resolveOrder(defaultIds(layout), order)
    storage.setItem(layoutKey(displayId, layout.id), JSON.stringify({ v: STORAGE_FORMAT, layout: layout.version, order: clean }))
    return true
  } catch {
    return false
  }
}

/** Deletes this display's override and returns the current default. */
export function resetOrder(storage: StorageLike | null, displayId: string, layout: LayoutDefinition): string[] {
  try {
    storage?.removeItem(layoutKey(displayId, layout.id))
  } catch {
    // Nothing stored is the wanted end state either way.
  }
  return defaultIds(layout)
}

export function moveSlot(order: readonly string[], slotId: string, delta: number): string[] {
  const from = order.indexOf(slotId)
  const next = [...order]
  if (from < 0) return next
  const to = Math.min(next.length - 1, Math.max(0, from + delta))
  next.splice(from, 1)
  next.splice(to, 0, slotId)
  return next
}

/** Exchanges two groups' places. Unknown or equal IDs change nothing. */
export function swapSlots(order: readonly string[], first: string, second: string): string[] {
  const next = [...order]
  const a = next.indexOf(first)
  const b = next.indexOf(second)
  if (a < 0 || b < 0 || a === b) return next
  next[a] = second
  next[b] = first
  return next
}
