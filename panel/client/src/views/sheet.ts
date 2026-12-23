import type { Readable } from '../core/store.ts'
import { sheetGesture, type SheetPoint } from '../core/sheet-gesture.ts'

interface Lifetime { epoch: number | null; available: boolean; stale: boolean; denied: boolean; requestedViewId: string; grants?: unknown }
interface Options { close(): void; enabled?: boolean; state?: Readable<Lifetime> }
const interactive = 'a,button,input,select,textarea,label,canvas,video,audio,iframe,img,svg,[contenteditable],[role="button"],[role="slider"],[role="switch"],[role="textbox"],[role="application"],[tabindex],[data-sheet-no-drag]'

/** Deliberately local: scrolling, sliders, shelves and drawing retain their own gestures. */
export function sheetSpace(target: Element, root: HTMLElement): boolean {
  if (target.closest('[data-sheet]') !== root) return false
  if (target.closest('[data-sheet-handle]')) return true
  if (target.closest(interactive)) return false
  for (let at: Element | null = target; at && at !== root; at = at.parentElement) {
    const style = getComputedStyle(at)
    if (/(auto|scroll)/.test(style.overflowX + style.overflowY) &&
      (at.scrollHeight > at.clientHeight || at.scrollWidth > at.clientWidth)) return false
  }
  return true
}

/** What dims the page behind this sheet: Home's own, or the room's when a detail covers a room. */
const backdrop = (node: HTMLElement) => (node.parentElement?.closest('[data-sheet]') ?? document).querySelector<HTMLElement>('.scrim')

let cancelExit: (() => void) | undefined

/** Capture just this sheet. The browser retains pixels (including scroll and
 * media), while the component unmounts before the first frame of the slide. */
function slideOut(node: HTMLElement, { close, state }: Options) {
  const hash = window.location.hash
  const room = node.classList.contains('room')
  const shield = document.createElement('div')
  shield.className = 'sheet-exit'
  shield.setAttribute('aria-hidden', 'true')
  // Keep a second press from reaching the exposed controls or stealing focus.
  const swallow = (event: Event) => { event.preventDefault(); event.stopImmediatePropagation() }
  for (const type of ['pointerdown', 'touchstart', 'click']) shield.addEventListener(type, swallow, { passive: false })
  document.body.append(shield)
  node.style.viewTransitionName = 'sheet'
  // It leaves the page with the sheet, so its last picture fades beside it.
  const scrim = backdrop(node)
  if (scrim) scrim.style.viewTransitionName = 'scrim'
  function unmount() {
    // A skipped transition still invokes its callback. Never dismiss a replacement.
    if (!node.isConnected || window.location.hash !== hash) return
    // goHome() queues a hashchange. Hide the real room now so even the
    // intervening frame can only show the browser's old image.
    node.style.display = 'none'
    if (scrim) scrim.style.display = 'none'
    close()
  }
  let transition: ViewTransition
  try {
    transition = document.startViewTransition(unmount)
  } catch {
    shield.remove()
    unmount()
    return
  }
  function cancel() { transition.skipTransition() }
  cancelExit = cancel
  function navigated() {
    if (!room || window.location.hash !== '#/') cancel()
  }
  function hidden() { if (document.hidden) cancel() }
  window.addEventListener('hashchange', navigated)
  document.addEventListener('visibilitychange', hidden)
  let opening: Lifetime | undefined
  const unsubscribe = state?.subscribe(next => {
    if (!opening) { opening = next; return }
    // The room's own return to Home replaces its epoch and grants.
    const goingHome = room && next.requestedViewId === 'home' && window.location.hash === '#/'
    if (next.denied || next.stale !== opening.stale || next.available !== opening.available ||
      (!goingHome && (next.requestedViewId !== opening.requestedViewId ||
        next.epoch !== opening.epoch || next.grants !== opening.grants))) cancel()
  })
  function remove() {
    if (cancelExit === cancel) cancelExit = undefined
    unsubscribe?.()
    window.removeEventListener('hashchange', navigated)
    document.removeEventListener('visibilitychange', hidden)
    shield.remove()
  }
  // Skipping rejects ready, but finished still waits for the update callback.
  void transition.ready.catch(() => {})
  void transition.finished.then(remove, remove)
}

export function sheet(node: HTMLElement, initial: Options) {
  cancelExit?.()
  let options = initial
  let closing = false
  let spent = false
  let origin: SheetPoint | undefined
  let pointer: number | undefined
  let touch: number | undefined
  const gesture = sheetGesture()
  const reduced = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const point = (x: number, y: number): SheetPoint => ({ x, y, time: performance.now() })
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
  let height = 1
  function place(offset: number) {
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
    const offset = transform === 'none' ? 0 : new DOMMatrixReadOnly(transform).m42
    node.classList.remove('sheet-enter', 'sheet-settle')
    if (offset) place(offset)
    return offset
  }
  function began(next: SheetPoint) {
    origin = next
    spent = false
    height = node.clientHeight || 1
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
    node.style.transform = ''
    scrim?.removeAttribute('style')
  }
  function settle() {
    if (closing) return
    if (node.style.transform && !reduced()) node.classList.add('sheet-settle')
    reset()
  }
  function dismiss(event: Event) {
    if (options.enabled === false) return
    event.preventDefault()
    event.stopPropagation()
    if (closing) return
    closing = true
    reset()
    cancelExit?.()
    interrupt()
    node.inert = true
    // Never reset the transform before capture, even for a room whose route
    // change is asynchronous. Reduced motion and older WebViews close directly.
    if (!reduced() && !document.hidden && typeof document.startViewTransition === 'function') slideOut(node, options)
    else options.close()
  }
  function release(event: Event, last: SheetPoint) {
    if (spent) swallowRelease()
    const offset = gesture.end(last, node.clientHeight)
    if (offset === undefined) { settle(); return }
    place(offset)
    dismiss(event)
  }
  function start(event: PointerEvent) {
    if (event.pointerType === 'touch' || !event.isPrimary || event.button !== 0 || options.enabled === false || closing ||
      event.defaultPrevented || !(event.target instanceof Element) || !sheetSpace(event.target, node)) return
    pointer = event.pointerId
    began(point(event.clientX, event.clientY))
  }
  function move(event: PointerEvent) {
    if (pointer !== event.pointerId) return
    const offset = offsetAt(point(event.clientX, event.clientY))
    if (offset === undefined) return
    event.preventDefault()
    place(offset)
    try {
      if (!node.hasPointerCapture(event.pointerId)) node.setPointerCapture(event.pointerId)
    } catch { settle() }
  }
  function end(event: PointerEvent) {
    if (pointer !== event.pointerId) return
    release(event, point(event.clientX, event.clientY))
  }
  function pointercancel(event: PointerEvent) {
    if (pointer === event.pointerId) settle()
  }
  function touchstart(event: TouchEvent) {
    if (event.touches.length !== 1) { settle(); return }
    if (options.enabled === false || closing || event.defaultPrevented || !(event.target instanceof Element) || !sheetSpace(event.target, node)) return
    const first = event.touches[0]
    touch = first.identifier
    began(point(first.clientX, first.clientY))
  }
  function touchmove(event: TouchEvent) {
    if (touch === undefined) return
    if (event.touches.length !== 1) { settle(); return }
    const first = event.touches[0]
    if (first.identifier !== touch) { settle(); return }
    const offset = offsetAt(point(first.clientX, first.clientY))
    if (offset === undefined) return
    if (event.cancelable) event.preventDefault()
    place(offset)
  }
  function touchend(event: TouchEvent) {
    if (touch === undefined) return
    const last = Array.from(event.changedTouches).find(item => item.identifier === touch)
    if (last) release(event, point(last.clientX, last.clientY))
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
  node.addEventListener('sheet-dismiss', dismiss, { signal })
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
      node.classList.remove('sheet-enter', 'sheet-settle')
      reset()
      listeners.abort()
    },
  }
}
