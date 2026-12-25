import { arrange, assistant, detail, foreground, session, themeOpen } from '../shell/runtime.ts'
import { give, stands, tileEpoch, tileRequest } from './card-actions.ts'
import { doing, musicSheet, type Operation, type Player, type Sheet } from './music-sheet.ts'
import type { Entry } from './view-model.ts'

/**
 * What the speaker card on Home does, as opposed to what it draws. It loads with the first
 * touch. From then on the card shows the gateway's reading and follows each press to its end.
 */
export function homeMusic(home: string, show: (view: Sheet, told: string) => void) {
  let sheet: ReturnType<typeof musicSheet>
  let stop = () => {}
  let last = ''
  /** A press on its way: its number, and the epoch it was made in. Whatever covers Home meanwhile does not stop it. */
  let sent: { given: number; epoch?: number } | undefined
  let sending = false

  function open() {
    stop()
    const next = sheet = musicSheet(home, () => assistant.get() ? undefined : stands(sent?.epoch) ? sent!.epoch : tileEpoch(),
      (_, epoch, body) => tileRequest('music', epoch, body, sent?.given), window.location.origin)
    const stops = [
      next.subscribe(view => {
        ({ sending } = view)
        show(view, view.pending ? doing[view.pending] : view.note)
      }),
      ...[session.state, detail, themeOpen, arrange, foreground, assistant].map(layer => layer.subscribe(next.sync)),
    ]
    stop = () => {
      for (const each of stops) each()
      next.close()
    }
  }
  open()
  // A reading that could not be used ends the controls for good. A new touch is a new start.
  const ready = () => {
    if (sheet.ended()) open()
    return sheet
  }

  return {
    /** Home gets each change of the speaker first. Only then is there something new to read. */
    changed({ state, attributes, muted }: Entry) {
      const now = JSON.stringify([state, attributes, muted])
      if (last && now !== last) void sheet.read()
      last = now
    },
    /** `since` is when it was pressed, and `same` whether the track is still the one that was shown then. */
    press(player: Player, op: Operation, percent: number | undefined, since: number, same: () => boolean) {
      if (sending) return
      void give(given => {
        const mine = sent = { given, epoch: tileEpoch() }
        return (player.id ? sheet.act(player, op, percent, since) : ready().first(op, percent, since, same)).finally(() => {
          if (sent !== mine) return
          sent = undefined
          sheet.sync()
        })
      })
    },
    launcher: () => ready().address(),
    close: () => stop(),
  }
}
