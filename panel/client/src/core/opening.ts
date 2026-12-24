/** For this long what has just opened takes no press: the second tap of a double tap belongs to the first. */
export const OPENING_MS = 350
let until = 0
let here = false
let x = 0
let y = 0

/** Call it on every change: a sheet that closes early leaves nothing behind. */
export function opening(open: boolean): void {
  until = open ? performance.now() + OPENING_MS : 0
  here = false
}

/** The same where something ends and another key comes back under the finger. A press at any other place counts, and ends it. */
export function ending(): void {
  opening(true)
  here = true
}

/**
 * Stops a pointer click that comes too early. While the code of a sheet still loads there is only
 * the scrim, and a click there would close it again. The sheet brings a shield of its own.
 * A click from the keyboard or a screen reader has no `detail` and always counts.
 */
export function dropEarly(event: MouseEvent): void {
  if (event.detail && event.timeStamp < until && !(here && Math.hypot(event.clientX - x, event.clientY - y) > 40)) return event.stopPropagation()
  if (here) until = 0
  x = event.clientX
  y = event.clientY
}
