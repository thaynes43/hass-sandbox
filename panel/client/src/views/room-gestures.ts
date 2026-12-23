import type { DeviceControls } from '../core/device-controls.ts'
import type { Entry } from '../core/view-model.ts'
import { devicePress } from './device-press.ts'

export const HOLD_MS = 500
/** A second tap this soon after the first is part of the same gesture. */
export const REPEAT_MS = 700
/** A finger that bounces after a slide can land on another button. Nobody reaches one on purpose this soon. */
export const BOUNCE_MS = 250
const TAP_SLOP = 10

/**
 * A press on part of a tile. One that sends something does nothing within
 * REPEAT_MS of the last one that did on the same button, so a double tap cannot
 * undo itself once the first tap has landed. Another button waits only for BOUNCE_MS.
 */
export function tilePress() {
  type Run = (() => void) | undefined
  const { press, move, cancel, keyPress, invoke } = devicePress()
  let acted = -Infinity
  let actor: EventTarget | null
  let stamp = 0
  let x = 0
  let y = 0
  /** This button just acted in another way, such as a slide. */
  const rest = (event: Event) => { acted = event.timeStamp; actor = event.currentTarget }
  return {
    cancel, keyPress, rest,
    press(event: PointerEvent, run: Run, sends: boolean) {
      x = event.clientX
      y = event.clientY
      const { currentTarget } = event
      const again = event.timeStamp - acted < (currentTarget === actor ? REPEAT_MS : BOUNCE_MS)
      press(event, !sends || !run ? run : again ? undefined : () => { acted = stamp; actor = currentTarget; run() })
    },
    /** True once the finger has gone too far for a tap. */
    move(event: PointerEvent) {
      move(event)
      return Math.hypot(event.clientX - x, event.clientY - y) > TAP_SLOP
    },
    invoke(event: MouseEvent, run: Run) {
      stamp = event.timeStamp
      invoke(event, run)
    },
  }
}
/** Why a slide sent nothing: the device can no longer be set, or only the slide was cut off. */
export type Lost = 'blocked' | 'broken'
/** The same in the words of a tile and a sheet. */
export function notSent(lost: Lost, entry: Entry, controls: DeviceControls | undefined): string {
  return 'Not sent · ' + (lost === 'broken' ? 'Try again' : !controls?.live ? 'Connection lost' :
    entry.state && entry.state !== 'unavailable' && !controls.has(entry) ? 'Not allowed here' : 'Unavailable')
}

const SLIDE_START = 12
/** Sliding this far above or below the tile drops the level without sending it. */
const SLIDE_EXIT = 48

type Open = () => void

/**
 * Hold for details, as on the original room pages. A hold never writes: it
 * drops the press underneath and swallows the click its release would send,
 * which could otherwise land on the sheet that just opened.
 */
export function tileHold(root: () => EventTarget = () => window) {
  let start: { pointer: number; x: number; y: number; fire: Open } | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  // Set once a press has moved or opened details, so a late long press adds nothing.
  let spent = false

  function stop() {
    clearTimeout(timer)
    start = undefined
  }
  function swallowClick() {
    const target = root()
    const click = (event: Event) => {
      // Keyboard and assistive technology clicks have no pointer behind them.
      if ((event as MouseEvent).detail === 0) return
      event.preventDefault()
      event.stopImmediatePropagation()
      done()
    }
    const done = () => {
      target.removeEventListener('click', click, { capture: true })
      target.removeEventListener('pointerdown', done, { capture: true })
    }
    target.addEventListener('click', click, { capture: true })
    target.addEventListener('pointerdown', done, { capture: true })
  }
  /** `drop` abandons whatever this press would have done on release. */
  function down(event: PointerEvent, open: Open, drop?: Open) {
    stop()
    spent = false
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    const target = event.currentTarget as HTMLElement | null
    start = { pointer: event.pointerId, x: event.clientX, y: event.clientY, fire() {
      stop()
      spent = true
      drop?.()
      swallowClick()
      // The sheet returns focus to its opener. Touch has not focused it yet.
      target?.focus?.({ preventScroll: true })
      open()
    } }
    timer = setTimeout(start.fire, HOLD_MS)
  }
  function move(event: PointerEvent) {
    if (start?.pointer !== event.pointerId || Math.hypot(event.clientX - start.x, event.clientY - start.y) <= TAP_SLOP) return
    spent = true
    stop()
  }
  /** Android reports its own long press here. Right click and the menu key also open details. */
  function menu(event: MouseEvent, open: Open) {
    event.preventDefault()
    if (!event.isTrusted || spent) return
    if (start) start.fire()
    else open()
  }
  return { down, move, menu, stop }
}

/** What a slide sets: the level of a light or fan, or a speaker's volume. */
export type Dial = Pick<DeviceControls, 'level' | 'power'> & { zero?: boolean }

interface Drag {
  entry: Entry
  pointer: number
  x: number
  y: number
  box: Pick<DOMRect, 'left' | 'width' | 'top' | 'bottom'>
  value: number
  steps?: readonly number[]
  set(percent: number): void
  off?: () => void
  zero: boolean
  percent: number | null
}

/** The level under the pointer. A fan has only its own speeds, plus off when power is granted. */
export function levelAt(x: number, { left, width }: Pick<DOMRect, 'left' | 'width'>, steps?: readonly number[], off = false): number {
  const raw = width > 0 ? Math.max(0, Math.min(100, (x - left) / width * 100)) : 0
  if (!steps) return Math.max(off ? 0 : 1, Math.round(raw))
  return (off ? [0, ...steps] : [...steps]).reduce((best, step) => Math.abs(step - raw) < Math.abs(best - raw) ? step : best)
}

/**
 * Slide across a tile to set its level, sent once on release. The first
 * movement picks the axis, so a scroll that starts on a tile stays a scroll.
 * Zero turns the device off through its power grant; on a speaker it is a level like any other. A newer
 * reading does not touch the slide: a light fades under the finger, and the person still gets the level they
 * let go of. What is sent goes through the handles of that moment. A device that can no longer be set ends the
 * slide, and `show` hears why. `sent` hears the level just before it goes out, so the tile need not fall back
 * to its old reading while it waits.
 */
export function levelSlide(show: (percent: number | null, lost?: Lost) => void, sent?: (percent: number) => void) {
  let drag: Drag | undefined

  function cancel(lost?: Lost) {
    const shown = drag?.percent != null
    drag = undefined
    if (shown) show(null, lost)
  }
  /** What a level can do now. The press and every later reading ask this. */
  function reach(entry: Entry, controls: Dial | undefined) {
    const level = controls?.level(entry)
    if (!level?.enabled || level.pending) return
    const power = controls?.power(entry)
    return {
      entry, value: level.value, steps: level.steps, set: level.invoke,
      off: power?.enabled ? power.invoke : undefined, zero: !!(power?.enabled || controls?.zero),
    }
  }
  function down(event: PointerEvent, entry: Entry, controls: Dial | undefined, box: Drag['box'] | undefined) {
    cancel()
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary || !box) return
    const now = reach(entry, controls)
    if (now) drag = { ...now, box, pointer: event.pointerId, x: event.clientX, y: event.clientY, percent: null }
  }
  function move(event: PointerEvent) {
    if (!drag || drag.pointer !== event.pointerId || !event.isTrusted) return
    if (drag.percent === null) {
      const dx = Math.abs(event.clientX - drag.x)
      const dy = Math.abs(event.clientY - drag.y)
      if (dy > TAP_SLOP) return cancel()
      if (dx < SLIDE_START || dx < dy * 2) return
      const button = event.currentTarget as HTMLElement | null
      try {
        button?.setPointerCapture?.(event.pointerId)
      } catch {
        return cancel()
      }
    } else if (event.clientY < drag.box.top - SLIDE_EXIT || event.clientY > drag.box.bottom + SLIDE_EXIT) {
      return cancel()
    }
    drag.percent = levelAt(event.clientX, drag.box, drag.steps, drag.zero)
    show(drag.percent)
  }
  function lost(event: PointerEvent) {
    // Touch implicitly captures the text span. Its loss bubbles when the
    // button takes over the slide. Only losing the button cancels it.
    if (event.target === event.currentTarget && event.pointerId === drag?.pointer) cancel('broken')
  }
  /** True when the release sent a level. */
  function up(event: PointerEvent) {
    if (!drag || drag.pointer !== event.pointerId || !event.isTrusted) return false
    if (drag.percent !== null) move(event)
    const done = drag
    cancel()
    if (!done || done.percent === null || done.percent === done.value) return false
    sent?.(done.percent)
    if (done.percent === 0 && done.off) done.off()
    else done.set(done.percent)
    return true
  }
  /** Keeps up with the device under the finger, and ends the slide once it can no longer be set. Ask before a release too. */
  function check(entry: Entry, controls: Dial | undefined) {
    if (!drag) return
    const now = drag.entry.key === entry.key && reach(entry, controls)
    if (now) drag = { ...drag, ...now }
    else cancel('blocked')
  }
  return { down, move, up, lost, cancel, check }
}
