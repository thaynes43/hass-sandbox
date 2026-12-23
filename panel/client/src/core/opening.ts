/** For this long what has just opened takes no press: the second tap of a double tap belongs to the first. */
export const OPENING_MS = 350

/**
 * Drops pointer clicks from now on until that time is over. While the code of a sheet still
 * loads there is only the scrim, which would close it again. The sheet brings a shield of its own.
 * A click from the keyboard or a screen reader has no `detail` and always counts.
 */
export function dropEarlyClicks(): () => void {
  const until = performance.now() + OPENING_MS
  const drop = (event: MouseEvent) => {
    if (!event.detail || event.timeStamp >= until) return
    event.preventDefault()
    event.stopPropagation()
  }
  window.addEventListener('click', drop, true)
  return () => window.removeEventListener('click', drop, true)
}
