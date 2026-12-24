import { assistant, detail, foreground, session, themeOpen } from '../shell/runtime.ts'
import { cardRequest } from './card-actions.ts'
import { openEpoch } from './card-epoch.ts'
import { musicSheet } from './music-sheet.ts'

/**
 * The controls of one speaker for as long as its sheet is open, on Home or in its room. Only this opening
 * may act, and only while it is the layer in front. A room asks nothing unless the gateway has named the card.
 */
export function connectMusic(key: string, place = 'home') {
  const layer = detail.get()
  let named = place === 'home'
  const sheet = musicSheet(key, () => named && detail.get() === layer && !assistant.get() ? openEpoch(true, false, place) : undefined,
    (name, epoch, body) => cardRequest(name, epoch, body, place), window.location.origin)
  return {
    ...sheet,
    /** Once it is on screen. What it returns ends it. */
    open() {
      const stops = [
        session.state.subscribe(({ cards }) => { named ||= !!cards?.includes('music') }),
        ...[session.state, detail, themeOpen, foreground, assistant].map(each => each.subscribe(sheet.sync)),
      ]
      // Speakers outside this view are only reported on a card read.
      const timer = window.setInterval(() => void sheet.read(), 3000)
      return () => {
        window.clearInterval(timer)
        for (const stop of stops) stop()
        sheet.close()
      }
    },
  }
}
