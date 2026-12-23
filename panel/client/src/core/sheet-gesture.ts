/** A dismissal starts on a handle or unused sheet space, never on a control/scroll surface. */
export interface SheetPoint { x: number; y: number; time: number }

export function sheetGesture() {
  let start: SheetPoint | undefined
  let offset = 0
  let dragging = false
  return {
    begin(point: SheetPoint) { start = point; offset = 0; dragging = false },
    move(point: SheetPoint): number | undefined {
      if (!start) return undefined
      const x = Math.abs(point.x - start.x)
      const y = point.y - start.y
      if (!dragging && (y < -8 || (x > 10 && x >= y))) {
        start = undefined
        return undefined
      }
      if (!dragging && y > 8 && y > x * 1.25) dragging = true
      if (!dragging) return undefined
      offset = Math.max(0, y)
      return offset
    },
    end(point: SheetPoint, height: number): boolean {
      if (start && dragging) offset = Math.max(0, point.y - start.y)
      const elapsed = start ? Math.max(1, point.time - start.time) : Infinity
      const close = dragging && (offset >= Math.min(160, Math.max(72, height * .18)) ||
        (offset >= 48 && elapsed < 500 && offset / elapsed >= .65))
      start = undefined
      offset = 0
      dragging = false
      return close
    },
    cancel() { start = undefined; offset = 0; dragging = false },
  }
}
