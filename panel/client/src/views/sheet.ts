import { sheetGesture, type SheetPoint } from '../core/sheet-gesture.ts'
import { cover, coverOpening } from './press-shield.ts'
import { left } from '../core/opening.ts'

interface Options { close(): void; enabled?: boolean }
const interactive = 'a,button,input,select,textarea,label,canvas,video,audio,iframe,img,svg,[contenteditable],[role="button"],[role="slider"],[role="switch"],[role="textbox"],[role="application"],[tabindex],[data-sheet-no-drag]'

/**
 * What would be lost with the sheet: the words in a field, or changes a form says are not saved.
 * A number box or a choice alone is a setting on show, as on the first page of Photos.
 */
const typing = 'textarea,input:not([type=range],[type=checkbox],[type=number]),[data-unsaved]'

/** Deliberately local: scrolling, sliders, shelves and drawing retain their own gestures. */
export function sheetSpace(target: Element, root: HTMLElement): boolean {
  if (target.closest('[data-sheet]') !== root) return false
  if (target.closest('[data-sheet-handle]')) return true
  if (target.closest(interactive) || root.querySelector(typing)) return false
  for (let at: Element | null = target; at && at !== root; at = at.parentElement) {
    const style = getComputedStyle(at)
    if (/(auto|scroll)/.test(style.overflowX + style.overflowY) &&
      (at.scrollHeight > at.clientHeight || at.scrollWidth > at.clientWidth)) return false
  }
  return true
}

/** What dims the page behind this sheet: Home's own, or the room's when a detail covers a room. */
const backdrop = (node: HTMLElement) => (node.parentElement?.closest('[data-sheet]') ?? document).querySelector<HTMLElement>('.scrim')

/** A sheet leaves over its whole height in this time. A faster finger only shortens it. */
const EXIT_MS = 280
/**
 * By then it is closed, whatever became of the motion. Half a second more than that takes, so a
 * slow display that starts late still shows its last frames.
 */
const LEFT_MS = 780

/**
 * Lets the sheet go on from where it is, at the speed it has, until it is off the screen. The
 * compositor moves it, so whatever the page is busy with cannot hold it up. Nothing is taken
 * away before the last frame.
 */
function slideOut(node: HTMLElement, scrim: HTMLElement | null, offset: number, speed: number, height: number) {
  const least = height / EXIT_MS
  const pace = Math.min(1, Math.max(.5, speed / least))
  const fast = Math.max(speed, least)
  // The first frame is one frame further already: it follows the last one of the finger.
  const from = Math.min(height, offset + 16 * pace * fast)
  // It begins at the finger's speed, or half the least one, and is never slower after that.
  const timing: KeyframeAnimationOptions = {
    duration: Math.max(90, (height - from) / fast), fill: 'forwards', easing: `cubic-bezier(.4,${.4 * pace},.7,${.5 + .2 * pace})`,
  }
  // What is behind comes back with it. Both stay as they end until they are removed.
  return [
    node.animate({ transform: [`translateY(${from}px)`, `translateY(${height}px)`] }, timing),
    scrim?.animate({ opacity: [1 - from / height, 0] }, timing),
  ]
}

export function sheet(node: HTMLElement, initial: Options) {
  // The second tap of a double tap must not land on a control that has just come under the finger.
  const opened = coverOpening()
  let options = initial
  let closing = false
  let gone = false
  let spent = false
  let leave: (() => void) | undefined
  let origin: SheetPoint | undefined
  let pointer: number | undefined
  let touch: number | undefined
  const gesture = sheetGesture()
  const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
  // The time of the event itself. A busy page may get to it much later.
  const point = (x: number, y: number, { timeStamp }: Event): SheetPoint => ({ x, y, time: timeStamp })
  node.setAttribute('data-sheet', '')

  function swallowRelease() {
    const done = () => {
      window.removeEventListener('click', swallow, true)
      window.removeEventListener('pointerdown', done, true)
      window.removeEventListener('touchstart', done, true)
    }
    const swallow = (event: MouseEvent) => {
      if (!event.detail) return
      event.preventDefault()
      event.stopImmediatePropagation()
      done()
    }
    window.addEventListener('click', swallow, true)
    window.addEventListener('pointerdown', done, true)
    window.addEventListener('touchstart', done, true)
  }
  const scrim = reduced() ? null : backdrop(node)
  // A replacement can inherit the background of a sheet that was still leaving.
  scrim?.removeAttribute('style')
  // The way out: a sheet of any height is gone after the height of the screen.
  let height = 1
  let offset = 0
  function place(to: number) {
    offset = to
    node.style.transform = `translateY(${offset}px)`
    if (!scrim) return
    // What is behind the sheet comes back as it goes down.
    scrim.style.transition = 'none'
    scrim.style.opacity = String(Math.max(0, 1 - offset / height))
  }
  // If pressed during an entrance or a short pull's return, take over at
  // the displayed position. Normal presses and moves need no style read.
  function interrupt() {
    if (!node.classList.contains('sheet-enter') && !node.classList.contains('sheet-settle')) return 0
    const transform = getComputedStyle(node).transform
    const shown = transform === 'none' ? 0 : new DOMMatrixReadOnly(transform).m42
    node.classList.remove('sheet-enter', 'sheet-settle')
    if (shown) place(shown)
    return shown
  }
  function began(next: SheetPoint) {
    origin = next
    spent = false
    height = window.innerHeight
    gesture.begin(next, interrupt())
  }
  function offsetAt(next: SheetPoint) {
    if (origin && Math.hypot(next.x - origin.x, next.y - origin.y) > 8) spent = true
    return gesture.move(next)
  }
  function reset() {
    gesture.cancel()
    pointer = undefined
    touch = undefined
    if (closing) return
    offset = 0
    node.style.transform = node.style.willChange = ''
    scrim?.removeAttribute('style')
  }
  function settle() {
    if (closing) return
    if (node.style.transform && !reduced()) node.classList.add('sheet-settle')
    reset()
  }
  function dismiss(event: Event, speed = 0) {
    if (options.enabled === false) return
    event.preventDefault()
    event.stopPropagation()
    if (closing) return
    closing = true
    reset()
    if (reduced() || document.hidden) { options.close(); return }
    height = window.innerHeight
    interrupt()
    const motion = slideOut(node, scrim, offset, speed, height)
    // Keep a second press from reaching the exposed controls or stealing focus.
    const uncover = cover()
    leave = () => {
      motion.forEach(part => part?.cancel())
      uncover()
    }
    // It always closes, and once: at the end of the motion, when something cuts that short, when
    // nobody can see it, or a moment after it was due if the browser never says that it ended.
    const end = () => {
      if (gone) return
      gone = true
      // A room is still there until its address has changed. It stays out of sight.
      motion.forEach(part => part?.finish())
      uncover()
      left()
      options.close()
    }
    setTimeout(end, LEFT_MS)
    document.addEventListener('visibilitychange', () => { if (document.hidden) end() }, { signal })
    void motion[0]!.finished.then(end, end)
    void motion[0]!.ready.then(() => { node.inert = true }, () => {})
  }
  function release(event: Event, last: SheetPoint) {
    if (spent) swallowRelease()
    const thrown = gesture.end(last, height)
    if (!thrown) { settle(); return }
    offset = thrown.offset
    dismiss(event, thrown.speed)
  }
  function start(event: PointerEvent) {
    if (event.pointerType === 'touch' || !event.isPrimary || event.button !== 0 || options.enabled === false || closing ||
      event.defaultPrevented || !(event.target instanceof Element) || !sheetSpace(event.target, node)) return
    pointer = event.pointerId
    began(point(event.clientX, event.clientY, event))
  }
  function move(event: PointerEvent) {
    if (pointer !== event.pointerId) return
    const offset = offsetAt(point(event.clientX, event.clientY, event))
    if (offset === undefined) return
    event.preventDefault()
    place(offset)
    try {
      if (!node.hasPointerCapture(event.pointerId)) node.setPointerCapture(event.pointerId)
    } catch { settle() }
  }
  function end(event: PointerEvent) {
    if (pointer !== event.pointerId) return
    release(event, point(event.clientX, event.clientY, event))
  }
  function pointercancel(event: PointerEvent) {
    if (pointer === event.pointerId) settle()
  }
  function touchstart(event: TouchEvent) {
    if (event.touches.length !== 1) { settle(); return }
    if (options.enabled === false || closing || event.defaultPrevented || !(event.target instanceof Element)) return
    const space = sheetSpace(event.target, node)
    // It may move in a moment. Drawn as a layer of its own by then, it needs no painting on the way.
    // Only while it is touched: a room with this hint would place the details in it by itself.
    if (space || event.target.closest('[data-sheet-close]') && event.target.closest('[data-sheet]') === node) node.style.willChange = 'transform'
    if (!space) return
    const first = event.touches[0]
    touch = first.identifier
    began(point(first.clientX, first.clientY, event))
    const place = event.target as HTMLElement
    for (const name of ['touchmove', 'touchend', 'touchcancel'] as const) place.addEventListener(name, apart, { signal, passive: false })
  }
  /**
   * What a touch began on can leave the page before it ends: a swipe turns its day, a timer runs out. The rest of the
   * touch is heard only there. Without it the sheet would stay halfway, and take the next tap for the end of this one.
   */
  function apart(event: TouchEvent) {
    if (node.contains(event.target as Node)) return
    if (event.type === 'touchmove') touchmove(event)
    else if (event.type === 'touchend') touchend(event)
    else settle()
  }
  function touchmove(event: TouchEvent) {
    if (touch === undefined) return
    if (event.touches.length !== 1) { settle(); return }
    const first = event.touches[0]
    if (first.identifier !== touch) { settle(); return }
    const offset = offsetAt(point(first.clientX, first.clientY, event))
    if (offset === undefined) return
    if (event.cancelable) event.preventDefault()
    place(offset)
  }
  function touchend(event: TouchEvent) {
    if (touch === undefined) { node.style.willChange = ''; return }
    const last = Array.from(event.changedTouches).find(item => item.identifier === touch)
    if (last) release(event, point(last.clientX, last.clientY, event))
    else settle()
  }
  function click(event: MouseEvent) {
    if (event.defaultPrevented || !(event.target instanceof Element) || event.target.closest('[data-sheet]') !== node) return
    if (event.target.closest('a') && (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)) return
    if (event.target.closest('[data-sheet-close]')) dismiss(event)
  }
  function keydown(event: KeyboardEvent) {
    if (event.key !== 'Tab' || event.defaultPrevented || options.enabled === false || closing ||
      (event.target instanceof Element && event.target.closest('[data-sheet]') !== node)) return
    const stops = Array.from(node.querySelectorAll<HTMLElement>('a[href],button,input,select,textarea,[tabindex]'))
      .filter(el => el.tabIndex >= 0 && !el.matches(':disabled') && !el.closest('[inert]') && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== 'hidden')
    if (!stops.length) return
    const index = stops.indexOf(document.activeElement as HTMLElement)
    if ((event.shiftKey && index <= 0) || (!event.shiftKey && (index < 0 || index === stops.length - 1))) {
      event.preventDefault()
      stops[event.shiftKey ? stops.length - 1 : 0].focus({ preventScroll: true })
    }
  }
  const listeners = new globalThis.AbortController()
  const { signal } = listeners
  node.addEventListener('keydown', keydown, { signal })
  node.addEventListener('sheet-dismiss', event => dismiss(event), { signal })
  node.addEventListener('click', click, { signal })
  node.addEventListener('pointerdown', start, { signal })
  node.addEventListener('pointermove', move, { signal })
  node.addEventListener('pointerup', end, { signal })
  node.addEventListener('pointercancel', pointercancel, { signal })
  node.addEventListener('touchstart', touchstart, { signal, passive: true })
  node.addEventListener('touchmove', touchmove, { signal, passive: false })
  node.addEventListener('touchend', touchend, { signal })
  node.addEventListener('touchcancel', settle, { signal })
  if (options.enabled !== false && !reduced()) node.classList.add('sheet-enter')
  const entered = (event: AnimationEvent) => { if (event.target === node) node.classList.remove('sheet-enter') }
  node.addEventListener('animationend', entered, { signal })
  return {
    update(next: Options) {
      options = next
      if (next.enabled === false) { node.classList.remove('sheet-enter', 'sheet-settle'); reset() }
    },
    destroy() {
      opened()
      // What was taken away has nothing left to close.
      gone = true
      leave?.()
      node.classList.remove('sheet-enter', 'sheet-settle')
      reset()
      listeners.abort()
    },
  }
}
