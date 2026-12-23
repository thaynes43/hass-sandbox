import { STORAGE_FORMAT, defaultIds, layoutKey, resolveOrder, type LayoutDefinition, type StorageLike } from './layout.ts'

// What changes an order. Home only reads one, so this loads with the first tap on Arrange.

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
