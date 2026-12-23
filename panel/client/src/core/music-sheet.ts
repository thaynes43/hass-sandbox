import { writable } from './store.ts'
import type { Entry } from './view-model.ts'

export const labels = {
  previous: 'Previous', play: 'Play', pause: 'Pause', next: 'Next',
  mute: 'Mute', unmute: 'Unmute', on: 'Turn on', off: 'Turn off', volume: 'Volume',
}
export type Operation = keyof typeof labels
export interface Player {
  id: string
  home: string
  revision: string
  label: string
  state: string
  percent: number | null
  muted: boolean | null
  title: string | null
  artist: string | null
  actions: Operation[]
}
export interface Launcher {
  readonly url: string
}
export interface Sheet {
  launcher?: Launcher
  launched: boolean
  players: Player[]
  current?: Player
  pending: boolean
  confirming: boolean
  note: string
}

const empty: Sheet = { launched: false, players: [], pending: false, confirming: false, note: '' }
const key = /^item_[a-f0-9]{24}$/

// The gateway and its frame-src policy pin the destination. Accept only a
// canonical cross-origin HTTPS DNS root, never player metadata or a deep link.
function launcherFor(raw: unknown, origin: string, previous?: Launcher): Launcher | undefined {
  if (typeof raw !== 'string' || raw.length > 262 || raw === origin + '/' ||
      !/^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\/$/.test(raw)) return
  // Revocation or a replacement invalidates any press on the previous target.
  return previous?.url === raw ? previous : { url: raw }
}

function valid(player: Player) {
  return player && typeof player.id === 'string' && key.test(player.id) &&
    typeof player.home === 'string' && key.test(player.home) &&
    typeof player.revision === 'string' && /^[a-f0-9]{32}$/.test(player.revision) &&
    typeof player.label === 'string' && player.label.length > 0 && player.label.length <= 80 &&
    ['playing', 'paused', 'idle', 'buffering', 'on', 'off', 'standby', 'unknown', 'unavailable'].includes(player.state) &&
    (player.percent === null || (Number.isInteger(player.percent) && player.percent >= 0 && player.percent <= 100)) &&
    (player.muted === null || typeof player.muted === 'boolean') &&
    [player.title, player.artist].every(value => value === null || (typeof value === 'string' && value.length <= 240)) &&
    Array.isArray(player.actions) && player.actions.every(op => typeof op === 'string' && Object.hasOwn(labels, op)) &&
    new Set(player.actions).size === player.actions.length
}

export function playerEntry(player: Player): Entry {
  return {
    key: player.id, label: player.label, group: 'music', kind: 'media_player', state: player.state,
    attributes: {
      ...(player.title && { media_title: player.title }),
      ...(player.artist && { media_artist: player.artist }),
      ...(player.percent !== null && { volume_level: player.percent / 100 }),
    },
  }
}

type Request = (name: string, epoch: number, body: Record<string, unknown>) => Promise<unknown>

/** One detail lifetime. Neither reconnects nor later reads can revive a closed sheet. */
export function musicSheet(
  openingKey: string, epoch: number | undefined, active: (captured: number) => boolean,
  request: Request, origin: string, now = Date.now,
) {
  const model = writable<Sheet>(empty)
  let closed = epoch === undefined
  let inFlight = false
  let confirmUntil = 0
  let waitingUntil = 0

  function close(note = '') {
    closed = true
    model.set({ ...empty, note })
  }
  function live() {
    if (!closed && epoch !== undefined && !active(epoch)) close()
    return !closed
  }

  async function read() {
    if (!live() || epoch === undefined || inFlight) return
    inFlight = true
    try {
      const { players, launcher: raw } = await request('music', epoch, { op: 'read' }) as {
        players: Player[]; launcher?: unknown
      }
      if (!live()) return
      if (!Array.isArray(players) || players.length > 10 || !players.every(valid) ||
          new Set(players.flatMap(p => [p.id, p.home])).size !== 2 * players.length) {
        return close('Controls unavailable')
      }
      const before = model.get()
      const opening = players.find(p => p.id === openingKey || p.home === openingKey)
      const selected = before.current ? players.find(p => p.id === before.current?.id) : opening
      // Never fall through to a different room if a binding disappears.
      if (!opening || !selected) return close()
      const unchanged = before.current?.id === selected.id && before.current.revision === selected.revision &&
        before.current.actions.join() === selected.actions.join()
      const current = unchanged ? before.current : selected
      const pending = unchanged && waitingUntil > now()
      const confirming = unchanged && confirmUntil > now()
      if (!pending) waitingUntil = 0
      if (!confirming) confirmUntil = 0
      // A changed reading can come from another controller. Show the reading
      // itself without attributing it to our request.
      const note = before.pending && !pending ? (unchanged ? 'No confirmation' : '') : before.note
      const launcher = launcherFor(raw, origin, before.launcher)
      const launched = !!launcher && launcher === before.launcher && before.launched
      model.set({ players, current, pending, confirming, note, launcher, launched })
    } catch (error) {
      if (!live()) return
      // A concurrent wall can briefly own the music endpoint. A busy
      // background read must not unload an already open player.
      if (model.get().launched && error instanceof Error && error.message === 'busy') return
      close('Controls unavailable')
    } finally {
      inFlight = false
    }
  }

  function launch(target: Launcher) {
    const view = model.get()
    if (!live() || !view.launcher || target !== view.launcher || view.pending || view.confirming) return
    model.set({ ...view, launched: true })
  }

  function back() {
    const view = model.get()
    if (view.launched) model.set({ ...view, launched: false })
  }

  function select(id: string) {
    const view = model.get()
    const player = view.players.find(p => p.id === id)
    if (!live() || view.launched || view.pending || !player) return
    confirmUntil = 0
    // Even selecting the same player releases any older gesture.
    model.set({ ...view, current: { ...player }, confirming: false, note: '' })
  }

  async function act(player: Player, op: Operation, percent?: number) {
    const view = model.get()
    if (!live() || epoch === undefined || view.launched || view.current !== player || view.pending || !player.actions.includes(op)) return
    if (view.confirming && op !== 'off') return
    if (inFlight) {
      model.set({ ...view, note: 'Refreshing · try again' })
      return
    }
    const body: Record<string, unknown> = { op, player: player.id, revision: player.revision }
    if (op === 'volume') {
      if (player.percent === null || percent === undefined || !Number.isInteger(percent) ||
          percent < 0 || percent > 100 || percent === player.percent) return
      body.percent = percent
    }
    if (op === 'off') {
      if (!view.confirming || now() >= confirmUntil) {
        confirmUntil = now() + 10_000
        model.set({ ...view, confirming: true, note: '' })
        return
      }
      body.confirm = true
    }
    confirmUntil = 0
    inFlight = true
    model.set({ ...view, pending: true, confirming: false, note: 'Sending…' })
    try {
      const result = await request('music', epoch, body) as { sent: boolean }
      if (!live()) return
      if (result.sent !== true) throw new Error('unconfirmed')
      // An ACK alone cannot move the slider or flip a toggle.
      waitingUntil = now() + 3000
      model.set({ ...model.get(), note: 'Waiting for player…' })
    } catch (error) {
      if (!live()) return
      const reason = error instanceof Error ? error.message : ''
      const note = reason === 'conflict' ? 'Player changed' : reason === 'rejected' ? 'Change refused' : 'No confirmation'
      model.set({ ...model.get(), pending: false, note })
    } finally {
      inFlight = false
    }
    await read()
  }

  return { subscribe: model.subscribe, read, select, act, launch, back, live, close }
}
