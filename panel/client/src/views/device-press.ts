/**
 * A button acts on the handle seen at press time, never a replacement from a
 * newer model. The native click is the only submission, including on touch.
 */
export function devicePress() {
  type Invoke = (() => void) | undefined
  let held: { target: EventTarget | null; invoke: Invoke } | undefined
  let origin: { pointer: number; x: number; y: number } | undefined

  function cancel(event: Event) {
    // A new press can precede the previous button's blur.
    if (held && held.target === event.currentTarget) {
      held.invoke = undefined
      origin = undefined
    }
  }
  function press(event: PointerEvent, invoke: Invoke) {
    if (!event.isTrusted || event.button !== 0 || !event.isPrimary) return
    // Chromium also reports a finger that lands on a disabled button, and it may lift once the button is enabled.
    held = { target: event.currentTarget, invoke: (event.currentTarget as HTMLButtonElement).disabled ? undefined : invoke }
    origin = { pointer: event.pointerId, x: event.clientX, y: event.clientY }
  }
  function move(event: PointerEvent) {
    if (origin?.pointer === event.pointerId && Math.hypot(event.clientX - origin.x, event.clientY - origin.y) > 10) cancel(event)
  }
  function keyPress(event: KeyboardEvent, invoke: Invoke) {
    if (event.key === 'Escape') cancel(event)
    if (!event.isTrusted || (event.key !== 'Enter' && event.key !== ' ')) return
    if (event.repeat) event.preventDefault()
    else held = { target: event.currentTarget, invoke }
  }
  function invoke(event: MouseEvent, fallback: Invoke) {
    if (!event.isTrusted) return
    // Assistive technology can send a click without pointer or key events.
    const action = held?.target === event.currentTarget ? held.invoke : event.detail === 0 ? fallback : undefined
    held = origin = undefined
    action?.()
  }
  return { press, move, cancel, keyPress, invoke }
}

/**
 * Code that a card needs only once somebody touches it. `wake` starts to load it as the
 * finger lands. `press` then does what was asked, once, and at once when the code is there.
 *
 * `show` says what became of a press that had to wait. A failed load is a failed press, and
 * the next press loads again. `valid` is asked after the wait, so that nothing is done for a
 * card, a session or a reading that has gone. A press older than `LATE_MS` is not done either:
 * nobody expects it any more. Presses that wait together are done in their order, and the
 * loaded code decides, as always, what to do with the second. `press` gives back what `run`
 * gave, or undefined for a failed press.
 */
export function firstTouch<T>(load: () => Promise<T>, show: (state: '' | 'waiting' | 'failed') => void) {
  let code: T | undefined
  let loading: Promise<unknown> | undefined
  const wake = () => loading ??= load().then(loaded => code = loaded, () => loading = undefined)
  return {
    wake: () => void wake(),
    async press<R>(run: (code: T) => R, valid?: () => boolean): Promise<Awaited<R> | undefined> {
      if (code) return await run(code)
      const late = Date.now() + LATE_MS
      show('waiting')
      await wake()
      const good = code && Date.now() < late && valid?.() !== false
      show(good ? '' : 'failed')
      if (good) return await run(code!)
    },
  }
}
/** How old a press may be when it is sent. */
export const LATE_MS = 5000
