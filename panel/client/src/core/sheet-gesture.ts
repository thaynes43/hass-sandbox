/** A dismissal starts on a handle or unused sheet space, never on a control/scroll surface. */
export interface SheetPoint { x: number; y: number; time: number }
/** Where the finger let go of the sheet, and how fast it was just before, in pixels per millisecond. */
export interface SheetThrow { offset: number; speed: number }

/** The speed is that of the last moments, not of the whole drag. */
const MOMENT = 100
/** A finger that has not moved for this long rests. */
const REST = 80
/** Going back by less than this is a trembling finger, not a change of mind. */
const TURN = 12

export function sheetGesture() {
  let start: SheetPoint | undefined
  let initial = 0
  let dragging = false
  let trail: SheetPoint[] = []
  // The way the finger goes, and the furthest it has come that way.
  let back = false
  let far = 0
  function cancel() { start = undefined; dragging = false }
  function follow(point: SheetPoint) {
    trail.push(point)
    while (trail.length > 2 && point.time - trail[0].time > MOMENT) trail.shift()
    if (back ? point.y > far + TURN : point.y < far - TURN) { back = !back; far = point.y }
    else far = back ? Math.min(far, point.y) : Math.max(far, point.y)
  }
  return {
    // An interrupted entrance or settle starts where the sheet is visible.
    begin(point: SheetPoint, offset = 0) {
      start = point
      initial = offset
      dragging = back = false
      trail = [point]
      far = point.y
    },
    move(point: SheetPoint): number | undefined {
      if (!start) return undefined
      const x = Math.abs(point.x - start.x)
      const y = point.y - start.y
      if (!dragging && (y < -8 || (x > 10 && x >= y))) {
        cancel()
        return undefined
      }
      follow(point)
      if (!dragging && y > 8 && y > x * 1.25) dragging = true
      return dragging ? Math.max(0, initial + y) : undefined
    },
    // A swipe that has started closes. It returns when the finger goes back up, went further to the
    // side than down, or rests near where it began. Only the user's pull counts. The release point also counts after a
    // coalesced move.
    end(point: SheetPoint, height: number): SheetThrow | undefined {
      const origin = start
      const moved = dragging
      cancel()
      if (!origin || !moved) return undefined
      if (point.y !== trail[trail.length - 1].y) follow(point)
      const first = trail[0]
      const last = trail[trail.length - 1]
      const speed = point.time - last.time > REST ? 0 : (last.y - first.y) / Math.max(1, last.time - first.time)
      const distance = point.y - origin.y
      if (back || distance < Math.max(16, Math.abs(point.x - origin.x)) || distance < Math.min(96, height * .12) && speed < .05) return undefined
      return { offset: initial + distance, speed }
    },
    cancel,
  }
}
