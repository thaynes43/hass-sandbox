import type { Entry } from './view-model.ts'
import { fit, offers, reported, scale, step, type Choice, type Degrees, type End, type Scale } from './thermostat.ts'

/** What a person asked of one thermostat, for as long as it does not say so itself. */
export interface Asked {
  target: Degrees
  choice: Partial<Record<Choice, string>>
  /** A command is on its way, or waits for the one before it. */
  busy: boolean
  /** It had the time to answer, and did not. */
  late: boolean
  note: string
}
export const NOTHING: Asked = { target: {}, choice: {}, busy: false, late: false, note: '' }

export const LATE = 'Not confirmed yet. That can take a few minutes.'
const LOST = 'Not sent. The connection was lost.'
const REFUSED: Record<string, string> = {
  rejected: 'Not changed. The thermostat did not take it.',
  conflict: 'Not changed. The thermostat is in another mode now.',
  unavailable: 'Not sent. Try again.',
  busy: 'Not sent. Try again.',
}

type Request = (body: Record<string, unknown>) => Promise<unknown>
type Op = Choice | 'target'
type Timer = ReturnType<typeof setTimeout> | undefined
type Value = string | number | null | undefined

const group = (entry: Entry, op: Choice) => offers(entry).keys.find(keys => keys.op === op)

interface Zone {
  entry: Entry
  asked: Asked
  /** Still to be sent, in this order. The value is read when its turn comes. */
  queue: Op[]
  /** What was reported at the first command, and all that was sent since. */
  seen: Partial<Record<End | Choice, { from: Value; sent: Value[] }>>
  /** Keys were pressed a moment ago, and more may follow. */
  settle: Timer
  late: Timer
  end: Timer
}

/**
 * Changes to the thermostats of one open sheet. Every value is absolute and is sent once. What was
 * asked stays on view until the thermostat reports it, reports something else, or had time enough.
 */
export function thermostatControl(request: Request, show: (asked: Record<string, Asked>) => void) {
  const zones = new Map<string, Zone>()
  let closed = false

  function publish() {
    if (!closed) show(Object.fromEntries([...zones].map(([key, { asked }]) => [key, asked])))
  }
  const say = (zone: Zone, change: Partial<Asked>) => { zone.asked = { ...zone.asked, ...change } }
  const idle = ({ asked: { target, choice } }: Zone) => !Object.keys(target).length && !Object.keys(choice).length
  function rest(zone: Zone) {
    clearTimeout(zone.late)
    clearTimeout(zone.end)
  }
  /** Whether a value of this kind has still to leave. */
  const unsent = (zone: Zone, op: Op) => zone.queue.includes(op) || (op === 'target' && !!zone.settle)

  function forget(zone: Zone, what: End | Choice) {
    delete zone.seen[what]
    const [target, choice]: [Record<string, unknown>, Record<string, unknown>] = [{ ...zone.asked.target }, { ...zone.asked.choice }]
    delete target[what]
    delete choice[what]
    say(zone, { target, choice })
  }
  function drop(zone: Zone, op: Op) {
    zone.queue = zone.queue.filter(waiting => waiting !== op)
    if (op !== 'target') return forget(zone, op)
    clearTimeout(zone.settle)
    zone.settle = undefined
    for (const end of ['temperature', 'low', 'high'] as const) forget(zone, end)
  }

  /** Lets go of what the thermostat says by now, and of what somebody else has chosen since. */
  function check(zone: Zone) {
    const { entry, asked: { target, choice } } = zone
    const says: Partial<Record<End | Choice, Value>> = { ...reported(entry) }
    for (const { op, now } of offers(entry).keys) says[op] = now
    for (const [what, value] of Object.entries({ ...target, ...choice }) as [End | Choice, Value][]) {
      const seen = zone.seen[what]
      if (!seen || unsent(zone, what in choice ? what as Choice : 'target')) continue
      // An earlier value of this sheet is on its way to the last one.
      const is = says[what]
      if (is === value || (is !== seen.from && !seen.sent.includes(is))) forget(zone, what)
    }
    if (!idle(zone)) return
    rest(zone)
    say(zone, { late: false, ...(zone.asked.note === LATE && { note: '' }) })
  }

  async function flush(zone: Zone) {
    const op = zone.asked.busy ? undefined : zone.queue.shift()
    if (!op) return
    const { entry, asked } = zone
    const sends: [End | Choice, Value, Value][] = op === 'target'
      ? (Object.keys(asked.target) as End[]).map(end => [end, reported(entry)[end], asked.target[end]])
      : [[op, group(entry, op)?.now, asked.choice[op]]]
    for (const [what, from, value] of sends) (zone.seen[what] ??= { from, sent: [] }).sent.push(value)
    rest(zone)
    say(zone, { busy: true, late: false, note: '' })
    let why = ''
    try {
      const answer = await request(op === 'target' ? { op, key: entry.key, mode: entry.state, ...asked.target }
        : { op, key: entry.key, value: asked.choice[op] }) as { status?: unknown } | null
      if (answer?.status !== 'sent') why = 'unconfirmed'
    } catch (error) {
      why = (error as Error).message
    }
    say(zone, { busy: false })
    // A newer value of the same kind is judged by its own answer.
    if (REFUSED[why] && !unsent(zone, op)) {
      drop(zone, op)
      say(zone, { note: REFUSED[why] })
    }
    // Also after the sheet was closed: what was pressed before is sent.
    if (zone.queue.length) {
      void flush(zone)
      return publish()
    }
    if (closed) return
    if (!idle(zone)) {
      const late = () => {
        // Back to what it says already: there is nothing to wait for.
        check(zone)
        if (!idle(zone)) say(zone, { late: true, note: LATE })
      }
      if (why && !REFUSED[why]) late()
      else zone.late = setTimeout(() => { late(); publish() }, 3000)
      // What does not come with the answer comes with the next poll, up to three minutes later. Well after that
      // it was not taken. The gateway forgets it then, too.
      zone.end = setTimeout(() => {
        for (const waiting of ['target', 'mode', 'preset', 'fan'] as const) drop(zone, waiting)
        say(zone, { late: false, note: 'Not confirmed. Check the thermostat.' })
        publish()
      }, 300_000)
    }
    publish()
  }
  function send(zone: Zone, op: Op) {
    zone.queue = [...zone.queue.filter(waiting => waiting !== op), op]
    void flush(zone)
    // It shows at once, also while the one before it is out.
    publish()
  }

  /** The live readings of the thermostats that this display may change now. */
  function observe(entries: readonly Entry[]) {
    if (closed) return
    for (const [key, zone] of zones) {
      if (entries.some(entry => entry.key === key)) continue
      const waiting = (['target', 'mode', 'preset', 'fan'] as const).filter(op => unsent(zone, op))
      for (const op of waiting) drop(zone, op)
      if (waiting.length) say(zone, { note: LOST })
    }
    for (const entry of entries) {
      const zone = zones.get(entry.key)
      if (!zone) {
        zones.set(entry.key, { entry, asked: NOTHING, queue: [], seen: {}, settle: undefined, late: undefined, end: undefined })
        continue
      }
      if (zone.entry === entry) continue
      const was = zone.entry.state
      zone.entry = entry
      if (idle(zone)) continue
      if (was !== entry.state && Object.keys(zone.asked.target).length) {
        // Degrees for Heat say nothing about Cool.
        const waiting = unsent(zone, 'target')
        drop(zone, 'target')
        if (waiting) say(zone, { note: REFUSED.conflict })
      }
      check(zone)
    }
    publish()
  }

  function turn(entry: Entry, end: End, to: (limits: Scale, target: Degrees) => number | undefined, now: boolean) {
    const zone = zones.get(entry.key)
    const limits = zone && scale(zone.entry)
    // For the mode that was under the finger, not one that came since.
    if (closed || !zone || !limits || zone.entry.state !== entry.state) return
    const said = reported(zone.entry)
    const all = { ...said, ...zone.asked.target }
    const value = end in said ? to(limits, all) : undefined
    if (value === undefined || value === all[end]) return
    clearTimeout(zone.settle)
    zone.settle = undefined
    // There and back again before anything left is no change.
    if (value === said[end] && !zone.seen[end] && !zone.asked.busy) forget(zone, end)
    else say(zone, { target: { ...zone.asked.target, [end]: value } })
    say(zone, { note: '' })
    if (Object.keys(zone.asked.target).length) {
      if (now) return send(zone, 'target')
      // Keys pressed one after the other are one change. The original waits as long.
      zone.settle = setTimeout(() => { zone.settle = undefined; send(zone, 'target') }, 1000)
    }
    publish()
  }

  return {
    observe,
    /** One press of − or +. A few in a row are sent as one. */
    nudge: (entry: Entry, end: End, by: 1 | -1) => turn(entry, end, (limits, target) => step(limits, target, end, by), false),
    /** Where a finger let go. */
    place: (entry: Entry, end: End, value: number) => turn(entry, end, (limits, target) => fit(limits, target, end, value), true),
    choose(entry: Entry, op: Choice, value: string) {
      const zone = zones.get(entry.key)
      if (closed || !zone) return
      const keys = group(zone.entry, op)
      if (!keys?.all.some(([offered]) => offered === value) || value === (zone.asked.choice[op] ?? keys.now)) return
      say(zone, { choice: { ...zone.asked.choice, [op]: value }, note: '' })
      if (zone.settle) {
        // The degrees that were just set belong to the mode before.
        clearTimeout(zone.settle)
        zone.settle = undefined
        send(zone, 'target')
      }
      send(zone, op)
    },
    /** A change that waits for the next key press goes out now: closing the sheet does not take it back. */
    close() {
      for (const zone of zones.values()) {
        rest(zone)
        if (!zone.settle) continue
        clearTimeout(zone.settle)
        zone.settle = undefined
        send(zone, 'target')
      }
      closed = true
    },
  }
}
