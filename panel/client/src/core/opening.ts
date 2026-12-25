/** For this long what has just opened takes no press: the second tap of a double tap belongs to the first. */
export const OPENING_MS = 350
/** Someone who taps on and on gets nothing, but no longer than this after the last tap that counted. */
const TAPPING_MS = 1600
let until = 0
let here = false
let early: boolean | undefined = false
/** The last whole tap: its place, until when a second one belongs to it, the key it met and the name of that key. */
let x = 0
let y = 0
let last = 0
let end = 0
/** A tap has been dropped there since. */
let tapping = false
let key: Element | null | undefined
let said: string | undefined

/** The key at the place of the last tap. Not the key under the finger: two keys side by side may be tapped in turn. */
const there = () => document.elementFromPoint(x, y)?.closest('a, button, input, select, label')
/** Its label, or its text without the numbers: those change by themselves, and "+1 min" becomes "+2 min" with each tap. */
const name = (of = there()) => of?.ariaLabel || of?.textContent?.replace(/\d/g, '')
/** Another key has come up at that place, or the same one means something else now. One drawn anew has the same name. */
const changed = () => name() !== said || there() !== key && key?.isConnected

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
export function opening(open: boolean, ms = OPENING_MS): void {
  until = open ? performance.now() + ms : 0
  here = false
  look()
}

/**
 * The same where something ends and another key comes back under the finger. A press at any other place counts, and ends it.
 * `ms` is longer where a child taps on and the key there would send, move or replace something.
 */
export function ending(ms?: number): void {
  opening(true, ms)
  here = true
}

/** The sheet that the last tap has closed is off the screen only now, and only now another key lies there. */
export function left(): void {
  const now = performance.now()
  if (now < last + 500) last = Math.min(now + OPENING_MS, end)
}

/** While a press that does not count lasts, the finger finds no key, so none looks pressed (app.css). A list still scrolls. */
const look = (none = false) => document.body.toggleAttribute('data-stopped', none)

/**
 * Stops a press that comes too early, and its click with it: a bar or a wheel already starts with the press.
 * While the code of a sheet still loads there is only the scrim, and a click there would close it again. The sheet
 * brings a shield of its own. A click from the keyboard or a screen reader has no `detail` and always counts.
 */
export function dropEarly(event: MouseEvent): void {
  const press = event.type === 'pointerdown'
  const on = event.target as Element
  const far = Math.hypot(event.clientX - x, event.clientY - y) > 40
  // Without a call from anybody: a quick second tap at the same place counts only where the same key still lies there.
  // Each tap that is dropped starts the time anew: a child taps "Close" three or four times.
  // The keys of a door or a lock have an order of their own for that, and Stop always counts.
  const soon = event.timeStamp < until && !(here && far) ||
    press && !far && event.timeStamp < last && !on.closest('[class^="entry-"]') && (tapping || changed())
  if (press) early = soon
  if ((press || event.detail) && (soon || early)) {
    early = press // its click goes with it
    // The shield over a sheet that opens or closes (press-shield.ts) lets no click come, and nothing under it lights up.
    look(press && on.className !== 'sheet-exit')
    if (press) {
      if (!far) {
        tapping = true
        last = Math.min(event.timeStamp + OPENING_MS, end)
      }
      // Its click ends it. There is none after a scroll or a long press.
      addEventListener('pointercancel', () => look(), { once: true })
      setTimeout(look, 1000)
    }
    event.preventDefault() // it takes no focus either, and a label passes no click on to its field
    return event.stopPropagation()
  }
  if (here) until = 0
  if (press) return // the place is that of a whole tap
  x = event.clientX
  y = event.clientY
  last = event.timeStamp + OPENING_MS
  end = event.timeStamp + TAPPING_MS
  tapping = false
  key = there()
  said = name()
  // This key may ask for something. What is waited for already goes on counting.
  if (!document.querySelector('.wait')) quiet()
}
