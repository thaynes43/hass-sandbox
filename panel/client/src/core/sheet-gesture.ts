/** A dismissal starts on a handle or unused sheet space, never on a control/scroll surface. */
export interface SheetPoint { x: number; y: number; time: number }

export function sheetGesture() {
  let start: SheetPoint | undefined
  let initial = 0
  let dragging = false
  function cancel() { start = undefined; dragging = false }
  return {
    // An interrupted entrance or settle starts where the sheet is visible.
    begin(point: SheetPoint, offset = 0) { start = point; initial = offset; dragging = false },
    move(point: SheetPoint): number | undefined {
      if (!start) return undefined
      const x = Math.abs(point.x - start.x)
      const y = point.y - start.y
      if (!dragging && (y < -8 || (x > 10 && x >= y))) {
        cancel()
        return undefined
      }
      if (!dragging && y > 8 && y > x * 1.25) dragging = true
      return dragging ? Math.max(0, initial + y) : undefined
    },
    // Only the user's pull counts towards dismissal. Use the release point
    // for both the threshold and the final transform, even after a coalesced move.
    end(point: SheetPoint, height: number): number | undefined {
      const origin = start
      const moved = dragging
      cancel()
      if (!origin || !moved) return undefined
      const distance = point.y - origin.y
      const elapsed = Math.max(1, point.time - origin.time)
      if (distance >= Math.min(160, Math.max(72, height * .18)) ||
        (distance >= 48 && elapsed < 500 && distance / elapsed >= .65)) return initial + distance
      return undefined
    },
    cancel,
  }
}
