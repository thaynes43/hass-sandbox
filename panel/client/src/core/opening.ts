/** For this long what has just opened takes no press: the second tap of a double tap belongs to the first. */
export const OPENING_MS = 350
let until = 0
let here = false
let early = false
/** The last whole tap: its place, until when a second one belongs to it, the key it met and the words on that key. */
let x = 0
let y = 0
let last = 0
let key: Element | null | undefined
let said: string | null | undefined

/** The key at the place of the last tap. Not the key under the finger: two keys side by side may be tapped in turn. */
const there = () => document.elementFromPoint(x, y)?.closest('a, button, input, select, label, [role]')
const words = (of = there()) => of && (of.ariaLabel || of.textContent)
/** Another key has come up at that place. One that was only drawn anew says the same as before. */
const changed = () => there() !== key && (key?.isConnected || words() !== said)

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
 * Stops a press that comes too early, and its click with it: a bar or a wheel already starts with the press.
 * While the code of a sheet still loads there is only the scrim, and a click there would close it again. The sheet
 * brings a shield of its own. A click from the keyboard or a screen reader has no `detail` and always counts.
 */
export function dropEarly(event: MouseEvent): void {
  const press = event.type === 'pointerdown'
  const far = Math.hypot(event.clientX - x, event.clientY - y) > 40
  // Without a call from anybody: a quick second tap at the same place counts only where the same key still lies there.
  const soon = event.timeStamp < until && !(here && far) || press && !far && event.timeStamp < last && changed()
  if (press) early = soon
  if ((press || event.detail) && (soon || early)) {
    early = press // its click goes with it
    event.preventDefault() // it takes no focus either, and a label passes no click on to its field
    return event.stopPropagation()
  }
  if (here) until = 0
  if (press) return // the place is that of a whole tap
  x = event.clientX
  y = event.clientY
  last = event.timeStamp + OPENING_MS
  key = there()
  said = words()
}
