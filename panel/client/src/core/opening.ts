/** For this long what has just opened takes no press: the second tap of a double tap belongs to the first. */
export const OPENING_MS = 350
let until = 0
let here = false
let early = false
let x = 0
let y = 0
let words: ReturnType<typeof setTimeout> | undefined

/**
 * For 2.5 seconds nothing says that it waits (kitchen.css). An answer usually comes long before that, and a word
 * that comes and goes is all that anybody would notice. The time counts from what someone did, so whatever takes the
 * place of such a word goes on with it.
 */
export function quiet(): void {
  clearTimeout(words)
  hush(true)
  words = setTimeout(hush, 2500, false)
}
const hush = (on: boolean) => document.body.classList.toggle('early', on)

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
  const soon = event.timeStamp < until && !(here && Math.hypot(event.clientX - x, event.clientY - y) > 40)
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
  // This key may ask for something. What is waited for already goes on counting.
  if (!document.querySelector('.wait')) quiet()
}
