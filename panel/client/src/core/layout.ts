/**
 * Everyday layout and per-display ordering. Slot IDs are stable: they never
 * derive from a label, a position or a component filename, and they key both
 * the mounted view instance and the stored preference.
 */
export interface SlotDefinition {
  /** Stable slot ID. */
  id: string
  /** Stable feature ID the slot mounts. */
  featureId: string
  label: string
  /** Twelve-column span on the wall display. */
  span: number
}

export interface LayoutDefinition {
  id: string
  version: number
  slots: readonly SlotDefinition[]
}

export const EVERYDAY_LAYOUT: LayoutDefinition = {
  id: 'everyday',
  version: 1,
  slots: [
    { id: 'home.lamp', featureId: 'fixture.lamp', label: 'Fixture lamp', span: 6 },
    { id: 'home.rooms', featureId: 'fixture.summary', label: 'Rooms', span: 3 },
    { id: 'home.calendar', featureId: 'fixture.summary', label: 'Calendar', span: 3 },
    { id: 'home.timers', featureId: 'fixture.summary', label: 'Timers', span: 3 },
    { id: 'home.status', featureId: 'fixture.summary', label: 'Panel status', span: 3 },
  ],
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

/** Missing, unreadable or wrongly shaped preferences load the default. */
export function loadOrder(storage: StorageLike | null, displayId: string, layout: LayoutDefinition): string[] {
  let saved: unknown = null
  try {
    const text = storage?.getItem(layoutKey(displayId, layout.id))
    const parsed: unknown = text ? JSON.parse(text) : null
    if (typeof parsed === 'object' && parsed !== null && 'v' in parsed && parsed.v === STORAGE_FORMAT && 'order' in parsed) {
      saved = parsed.order
    }
  } catch {
    saved = null
  }
  return resolveOrder(defaultIds(layout), saved)
}

/** Layout order is the only thing the client persists. */
export function saveOrder(
  storage: StorageLike | null,
  displayId: string,
  layout: LayoutDefinition,
  order: readonly string[],
): boolean {
  try {
    if (!storage) return false
    const clean = resolveOrder(defaultIds(layout), order)
    storage.setItem(layoutKey(displayId, layout.id), JSON.stringify({ v: STORAGE_FORMAT, order: clean }))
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
