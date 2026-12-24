import type { Key, KeyRow } from './device-keys.ts'
import type { ReadOnlySessionState, SessionState } from './session.ts'
import { writable } from './store.ts'
import type { Entry, Track } from './view-model.ts'

export const labels = {
  previous: 'Previous', play: 'Play', pause: 'Pause', next: 'Next',
  mute: 'Mute', unmute: 'Unmute', on: 'Turn on', off: 'Turn off', volume: 'Volume', key: '', seek: '',
}
export type Operation = keyof typeof labels
/** What the card says between a press and the speaker's own report. */
export const doing: Record<Operation, string> = {
  previous: 'Going back…', play: 'Starting…', pause: 'Pausing…', next: 'Skipping…', mute: 'Muting…',
  unmute: 'Unmuting…', on: 'Turning on…', off: 'Turning off…', volume: 'Setting volume…', key: 'Changing…', seek: 'Moving…',
}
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
  /** Source, shuffle and repeat, as the gateway words them. */
  keys?: KeyRow[]
  /** Where its track was when the gateway answered, and whether it can be moved. */
  track?: Track & { at: number; set?: true }
}
/** One pressed key of those rows: the command, the key's own value, what goes with it, what its second line said and what to say if nothing comes of it. */
export interface Choice { op: string; value: string; args?: Record<string, number | boolean>; says?: string; miss?: string }
export interface Sheet {
  /** Where Music Assistant opens. Present only while the gateway offers it to this display. */
  launcher?: string
  players: Player[]
  current?: Player
  /** The operation asked for and not yet seen on the player. */
  pending?: Operation
  /** True until the gateway has answered it. The next press can follow from then on. */
  sending: boolean
  /** The volume or the second asked for, until the player reports it or the wait ends. */
  wanted?: number
  /** The key asked for, as long as `pending` is `key`. */
  choice?: Choice
  confirming: boolean
  note: string
}

/**
 * Whether this display may act on Home, by its last good answer. A reconnect, or an outage of Home
 * Assistant, takes the grants away for a while and says nothing about that: `before` holds.
 */
export function mayAct(state: ReadOnlySessionState | SessionState, before = false): boolean {
  if (state.phase !== 'live' || !state.available || state.stale || state.viewId !== 'home' || state.requestedViewId !== 'home') return before
  return 'grants' in state && !!state.grants?.length
}

/** The speakers of the last answer, for the first picture of the next sheet. None of them can be acted on. */
export let lastPlayers: Player[] = []

const empty: Sheet = { players: [], sending: false, confirming: false, note: '' }
const key = /^item_[a-f0-9]{24}$/
/** How long a player has to show a change before the panel says it saw none. */
const WAIT_MS = 6000
/** How old a press may be when it is sent. After that nobody expects it any more. */
const LATE_MS = 5000
const LATE = 'Not sent · try again'
const CHANGED = 'Player changed · try again'

// The gateway and its frame-src policy pin the destination. Accept only a
// canonical cross-origin HTTPS DNS root, never player metadata or a deep link.
function launcherFor(raw: unknown, origin: string): string | undefined {
  if (typeof raw === 'string' && raw.length <= 262 && raw !== origin + '/' &&
      /^https:\/\/(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\/$/.test(raw)) return raw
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
    new Set(player.actions).size === player.actions.length && (!player.keys || Array.isArray(player.keys))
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

/** Whether the reading now shows what was asked, some seconds ago. An acknowledgement alone never does. */
function seen(op: Operation, before: Player, now: Player, wanted?: number, choice?: Choice, ago = 0) {
  // A choice is where its row is now. A key that is on or off asks for the other once it was heard.
  // One that left the list is off, too.
  if (choice) return !!now.keys?.some(row => {
    const key = row.all.find(([value]) => value === choice.value && (row.op ?? value) === choice.op)?.[2]
    return row.op === choice.op && (row.now === choice.value || (!key && choice.args?.on === false)) ||
      key?.on !== undefined && JSON.stringify(key.with) !== JSON.stringify(choice.args)
  })
  if (op === 'volume') return now.percent === wanted
  // It plays on from there: nearer to that than to where it would be without. At the end of a track comes another one.
  if (op === 'seek') {
    const from = now.track && now.track.at - (now.state === 'playing' ? ago : 0)
    return from === undefined || now.title !== before.title || Math.abs(from - wanted!) <= Math.abs(from - before.track!.at)
  }
  if (op === 'next' || op === 'previous') return now.revision !== before.revision
  return now.state !== 'unavailable' && !now.actions.includes(op)
}

/** Whether the speaker still has the key that was pressed, with the same second line. */
const offers = ({ keys }: Player, { op, value, args, says }: Choice) => keys?.some(row => row.all.some(([key, , more]) =>
  key === value && (row.op ?? key) === op && more?.says === says && JSON.stringify(more?.with) === JSON.stringify(args)))

/**
 * The controls of one speaker, for the Home card and the Music sheet.
 *
 * `admission` is the epoch in which this surface may act now, or undefined while
 * it is covered, hidden or offline. Call `sync` on every change that can affect it.
 * Each admission is a new visit: no press, confirmation or late reply crosses over.
 */
export function musicSheet(
  openingKey: string, admission: () => number | undefined, request: Request, origin: string, now = Date.now,
) {
  const model = writable<Sheet>(empty)
  let epoch: number | undefined
  let visit = 0
  let closed = false
  let reading: Promise<void> | undefined
  let more = false
  let sending = false
  let confirmUntil = 0
  let deadline = 0
  let asked: Player | undefined
  let timer: ReturnType<typeof setTimeout> | undefined
  let fade: ReturnType<typeof setTimeout> | undefined

  function settle(patch: Partial<Sheet>) {
    asked = undefined
    clearTimeout(fade)
    model.set({ ...model.get(), pending: undefined, sending: false, wanted: undefined, choice: undefined, note: '', ...patch })
    // The result makes way for the artist again.
    if (patch.note) fade = setTimeout(() => model.set({ ...model.get(), note: '' }), 8000)
  }

  function sync() {
    const next = closed ? undefined : admission()
    if (next === epoch) return
    epoch = next
    visit++
    confirmUntil = 0
    sending = false
    reading = undefined
    clearTimeout(timer)
    const { current } = model.get()
    settle({ confirming: false, ...(current && { current: { ...current } }) })
    void read()
  }

  function close(note = '') {
    closed = true
    sync()
    model.set({ ...empty, note })
  }

  /** The current visit, or 0 while nothing may be sent. */
  function live() {
    sync()
    return epoch === undefined ? 0 : visit
  }

  const poll = () => void read()

  function accept(reply: unknown) {
    const { players, launcher: raw } = reply as { players: Player[]; launcher?: unknown }
    if (!Array.isArray(players) || players.length > 10 || !players.every(valid) ||
        new Set(players.flatMap(p => [p.id, p.home])).size !== 2 * players.length) {
      return close('Controls unavailable')
    }
    const before = model.get()
    const opening = players.find(p => p.id === openingKey || p.home === openingKey)
    const found = before.current ? players.find(p => p.id === before.current?.id) : opening
    // Never fall through to a different room if a binding disappears.
    if (!opening || !found) return close()
    // A room answers for its own speaker alone.
    lastPlayers = players.length < lastPlayers.length ? lastPlayers.map(old => players.find(({ id }) => id === old.id) ?? old) : players
    const same = before.current?.revision === found.revision && before.current.actions.join() === found.actions.join()
    // Time alone makes no new reading. A finger on a key stays on the same one.
    if (same) before.current!.track = found.track
    const confirming = same && confirmUntil > now()
    if (!confirming) confirmUntil = 0
    model.set({
      ...before, players, current: same ? before.current : found, confirming, launcher: launcherFor(raw, origin),
      note: before.players.length ? before.note : '',
    })
    if (!before.pending || !asked) return
    if (seen(before.pending, asked, found, before.wanted, before.choice, (now() - deadline + WAIT_MS) / 1000)) settle({})
    else if (now() < deadline) timer = setTimeout(poll, 1000)
    // Previous can restart the same track, which changes nothing the panel can see.
    else settle({ note: before.choice?.miss ?? (before.pending === 'previous' || before.pending === 'next' ? 'Sent · no change yet' : 'No confirmation') })
  }

  function read(): Promise<void> {
    const before = reading
    const at = live()
    if (!at || epoch === undefined || sending) return Promise.resolve()
    if (reading) {
      // A new admission has just started this one.
      if (reading !== before) return reading
      // The speaker may have changed after the gateway answered this one.
      more = true
      return reading
    }
    clearTimeout(timer)
    const task = request('music', epoch, { op: 'read' }).then(reply => {
      if (live() === at) accept(reply)
    }, () => {
      if (live() !== at) return
      // Another display can briefly hold the endpoint, and a reply can be lost.
      // Keep the last reading and ask again. The gateway refuses a stale press.
      const view = model.get()
      if (view.pending && now() >= deadline) settle({ note: 'No confirmation' })
      else if (!view.players.length) model.set({ ...view, note: 'Controls unavailable' })
      timer = view.pending ? setTimeout(poll, 1000) : setTimeout(poll, 5000)
    }).finally(() => {
      if (reading !== task) return
      reading = undefined
      if (more) void read()
    })
    more = false
    return reading = task
  }

  function select(id: string) {
    const player = model.get().players.find(p => p.id === id)
    if (!live() || model.get().sending || !player) return
    confirmUntil = 0
    // Even selecting the same player releases any older gesture.
    settle({ current: { ...player }, confirming: false })
  }

  /** Waits for a reading under way, but only while the press is young enough to be sent. */
  async function inTime(since: number, wait: Promise<void> | undefined) {
    if (wait) await Promise.race([wait, new Promise(resolve => setTimeout(resolve, 5000))])
    return now() - since < LATE_MS
  }

  async function act(player: Player, op: Operation, percent?: number, since = now(), choice?: Choice) {
    const at = live()
    const view = model.get()
    // Another song does not end a slide. Below it is told apart.
    const moves = op === 'seek'
    if (!at || epoch === undefined || (moves ? view.current?.id !== player.id : view.current !== player) ||
        view.sending || !(choice || moves || player.actions.includes(op))) return
    if (view.confirming && op !== 'off') return
    const body: Record<string, unknown> = { op: choice?.op ?? op, player: player.id, ...(choice && { args: choice.args }) }
    if (op === 'volume') {
      if (player.percent === null || percent === undefined || !Number.isInteger(percent) ||
          percent < 0 || percent > 100 || percent === player.percent) return
      body.percent = percent
    }
    if (moves) body.seconds = percent
    if (op === 'off') {
      if (!view.confirming || now() >= confirmUntil) {
        confirmUntil = now() + 10_000
        model.set({ ...view, confirming: true, note: '' })
        return
      }
      body.confirm = true
    }
    confirmUntil = 0
    // Show the request at once, marked as unconfirmed.
    settle({ pending: op, sending: true, wanted: percent, choice, confirming: false })
    // Neither a busy endpoint nor a changed reading lets a request through. Try
    // once more, except for a skip, which is relative to the track then playing.
    const absolute = !['next', 'previous', 'off'].includes(op)
    for (let retry = false; ; retry = true) {
      const young = await inTime(since, reading)
      if (live() !== at) return
      if (!young) return settle({ note: LATE })
      // A reading that arrived since the press is newer. It is still this speaker.
      const latest = model.get().current ?? player
      const target = absolute && latest.id === player.id ? latest : player
      if (!moves && seen(op, player, target, percent, choice)) return settle({})
      // It does what it said when the finger came down, also the second time, or nothing.
      if (choice ? !offers(target, choice) : moves && (target.title !== player.title || target.artist !== player.artist)) return settle({ note: CHANGED })
      let reason = ''
      sending = true
      try {
        const { sent } = await request('music', epoch, { ...body, revision: target.revision }) as { sent: boolean }
        if (sent !== true) reason = 'unconfirmed'
      } catch (error) {
        reason = error instanceof Error ? error.message : 'unconfirmed'
      }
      if (live() !== at) return
      sending = false
      if (!reason) {
        asked = { ...target }
        deadline = now() + WAIT_MS
        model.set({ ...model.get(), sending: false })
        return read()
      }
      if (!retry && (reason === 'busy' || (reason === 'conflict' && absolute))) {
        if (reason === 'busy') await new Promise(resolve => setTimeout(resolve, 1000))
        await read()
        continue
      }
      settle({
        // A choice is refused only when the speaker no longer offers just that.
        note: reason === 'conflict' || (choice && reason === 'rejected') ? CHANGED : reason === 'busy' ? 'Busy · try again'
          : reason === 'rejected' ? moves ? 'Not possible now' : 'Change refused' : 'No confirmation',
      })
      return read()
    }
  }

  /** A key of one of its rows. */
  const choose = (player: Player, { op }: KeyRow, value: string, more: Key[2]) =>
    act(player, 'key', undefined, undefined, { op: op ?? value, value, args: more?.with, says: more?.says, miss: more?.miss })

  /** Without a second the slide was cut off, and nothing is sent. Nor is it while this display may not ask. */
  function seek(player: Player, second?: number) {
    if (second !== undefined && live()) void act(player, 'seek', second)
    else if (!model.get().pending) settle({ note: LATE })
  }

  /** The reading under way, or a new one. */
  const latest = () => reading ?? read()

  /**
   * A press on a control that was drawn before there was a reading. The reading comes first,
   * and must agree: the speaker can do this, and a skip still means the track that was shown.
   */
  async function first(op: Operation, percent: number | undefined, since: number, same: () => boolean) {
    const at = live()
    if (!at || model.get().sending) return
    settle({ pending: op, sending: true, wanted: percent, confirming: false })
    const young = await inTime(since, latest())
    if (closed) return settle({ note: 'Controls unavailable' })
    if (live() !== at) return
    const { current } = model.get()
    const note = !young ? LATE : !current ? 'Controls unavailable' : !current.actions.includes(op) ? 'Not possible now'
      : (op === 'next' || op === 'previous') && !same() ? CHANGED : ''
    settle({ note })
    if (current && !note) await act(current, op, percent, since)
  }

  /** Where Music Assistant opens for this display now. */
  async function address() {
    const at = live()
    // Nor may the page open over whatever somebody does here later.
    if (!await inTime(now(), latest())) return undefined
    return !at || live() !== at ? undefined : model.get().launcher
  }

  return { subscribe: model.subscribe, sync, read, select, act, choose, seek, first, address, close, ended: () => closed }
}
