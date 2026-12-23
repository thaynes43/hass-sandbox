import type { Entry } from './view-model.ts'

export const endpoints = [
  { label: 'Heat', down: 'lowDown', up: 'lowUp' },
  { label: 'Cool', down: 'highDown', up: 'highUp' },
] as const
export type Step = (typeof endpoints)[number]['down' | 'up']

export const modeNames = { off: 'Off', heat: 'Heat', cool: 'Cool', auto: 'Auto', heat_cool: 'Heat/Cool' }
export type Mode = keyof typeof modeNames
export interface Modes {
  mode: Mode
  choices: Mode[]
  targets: (number | null)[]
  revision: string
}

export interface Targets {
  mode: 'auto' | 'heat_cool'
  low: number
  high: number
  revision: string
  choices: Partial<Record<Step, number>>
}
export interface Floor {
  key: string
  members: string[]
  range: Targets | null
  modes?: Modes | null
}

export interface ClimateState {
  zones: Floor[]
  ready: boolean
  /** The first answer, which says below which thermostat a sensor stands, is still on its way. */
  placing?: boolean
  pending?: string
  /** By key, what a thermostat reported at the press of the half-degree key that it still has to answer. */
  adjusting?: Record<string, string>
  /** By key, what a thermostat reported when it was sent a change that it has not reported yet. */
  late?: Record<string, string>
  note?: string
}

const keyPattern = /^item_[a-f0-9]{24}$/
const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const isRevision = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{32}$/.test(value)
const target = (value: unknown): value is number => typeof value === 'number' && value >= 60 && value <= 80

function modes(value: unknown): value is Modes {
  if (!isObject(value)) return false
  const { mode, choices, targets, revision } = value
  return isRevision(revision) &&
    Array.isArray(choices) && choices.length >= 2 && choices.length <= 5 &&
    choices.every(name => typeof name === 'string' && Object.hasOwn(modeNames, name)) &&
    new Set(choices).size === choices.length && choices.includes(mode) &&
    Array.isArray(targets) && targets.length === 3 &&
    targets.every(t => t === null || (typeof t === 'number' && Math.abs(t) <= 1000))
}

function targets(value: unknown): value is Targets {
  if (!isObject(value) || 'targets' in value) return false
  const { mode, low, high, revision, choices } = value
  if ((mode !== 'auto' && mode !== 'heat_cool') || !target(low) || !target(high) || high - low < 2 ||
    !isRevision(revision) || !isObject(choices)) return false
  return Object.entries(choices).every(([name, next]) => {
    if (!target(next) || !Number.isInteger(next * 2)) return false
    const heat = name === 'lowDown' || name === 'lowUp'
    if (!heat && name !== 'highDown' && name !== 'highUp') return false
    const delta = (next - (heat ? low : high)) * (name.endsWith('Up') ? 1 : -1)
    return delta > 0 && delta <= 1 && (heat ? high - next : next - low) >= 2
  })
}

/** The same as `report`, of what the gateway read. */
const said = (reading: Targets | Modes) =>
  JSON.stringify([reading.mode, ...('targets' in reading ? reading.targets : [null, reading.low, reading.high])])

/** A malformed or ambiguous map never enables a control or moves a tile. */
export function readFloors(value: unknown): Floor[] | undefined {
  if (!isObject(value) || !Array.isArray(value.zones) || value.zones.length > 2) return
  const keys = new Set<string>()
  for (const zone of value.zones) {
    if (!isObject(zone) || !Array.isArray(zone.members) || zone.members.length > 6 ||
      (zone.range !== null && !targets(zone.range)) || (zone.modes != null && !modes(zone.modes))) return
    if (zone.modes && zone.range && said(zone.modes) !== said(zone.range)) return
    for (const key of [zone.key, ...zone.members]) {
      if (typeof key !== 'string' || !keyPattern.test(key) || keys.has(key)) return
      keys.add(key)
    }
  }
  return value.zones
}

/** What a thermostat reports of its mode and targets. A command shows when this changes. */
export const report = ({ state, attributes: a }: Entry) =>
  JSON.stringify([state, a.temperature, a.target_temp_low, a.target_temp_high])

export const matches = (entry: Entry, reading: Targets | Modes) =>
  entry.kind === 'climate' && entry.group === 'climate' && report(entry) === said(reading)

/**
 * The keys of one thermostat. Before the answer they stand in their places already, with what the last one said or
 * the usual modes. None of those can be pressed: the sheet draws them disabled, and a reading made up here is never
 * one of the session's own, which is all that `press` takes.
 */
export function thermostatKeys(entry: Entry, { zones, ready }: ClimateState, allowed?: boolean): { range?: Targets; modes?: Modes } {
  if (!allowed) return {}
  const floor = zones.find(({ key }) => key === entry.key)
  const range = floor?.range && matches(entry, floor.range) ? floor.range : undefined
  const modes = floor?.modes && matches(entry, floor.modes) ? floor.modes : undefined
  const mode = entry.state as Mode
  if (ready || !Object.hasOwn(modeNames, mode) || (floor ? !floor.modes : zones.length)) return { range, modes }
  const { target_temp_low: low, target_temp_high: high } = entry.attributes
  const pair = (mode === 'auto' || mode === 'heat_cool') && (!floor || floor.range || floor.modes?.mode !== mode)
  const usual = (Object.keys(modeNames) as Mode[]).filter(name => name !== (mode === 'auto' ? 'heat_cool' : 'auto'))
  return {
    range: range ?? (pair && typeof low === 'number' && typeof high === 'number' ? { mode, low, high, revision: '', choices: {} } : undefined),
    modes: modes ?? { mode, choices: floor?.modes?.choices ?? usual, targets: [], revision: '' },
  }
}

/** What the last sheet was told, for the first picture of the next one. That sheet is not ready before its own answer. */
let last: Floor[] = []

type Request = (name: string, epoch: number, body: Record<string, unknown>) => Promise<unknown>

/** One lifetime per open sheet. Only the projected entries supply displayed readings. */
export function climateSession(epoch: () => number | undefined, request: Request, show: (state: ClimateState) => void) {
  const opened = epoch()
  let closed = opened === undefined
  let state: ClimateState = { ready: false, zones: closed ? [] : last }
  let entries: readonly Entry[] = []
  let adjusting: Record<string, string> = {}
  const late: Record<string, string> = {}
  let signature: string | undefined
  let reading = false
  let timer: ReturnType<typeof setTimeout> | undefined
  // A sensor that is drawn before its place is known would move. After three seconds that is better than no sensor.
  let placed = state.zones.length > 0
  let placer: ReturnType<typeof setTimeout> | undefined

  /** The keys are grey unless `next` says that they are ready. */
  function publish(next: Partial<ClimateState>) {
    state = { zones: state.zones, ready: false, ...next, adjusting, late }
    show(state)
  }

  function close(note?: string) {
    if (closed) return
    closed = true
    clearTimeout(timer)
    clearTimeout(placer)
    publish({ note })
  }

  function active() {
    if (!closed && epoch() !== opened) close()
    return !closed
  }

  async function read() {
    if (!active() || reading || state.pending) return
    const before = signature
    reading = true
    const placing = !placed && entries.length > 0
    if (placing) placer ??= setTimeout(() => { placed = true; publish({ ...state, placing: false }) }, 3000)
    publish({ ...state, ready: false, placing })
    try {
      const zones = readFloors(await request('climate', opened!, { op: 'read' }))
      if (!active()) return
      if (!zones) throw new Error()
      reading = false
      if (before !== signature) return void read()
      clearTimeout(placer)
      placed = true
      last = zones
      publish({ zones, ready: true })
    } catch {
      close('Climate controls unavailable.')
    }
  }

  /** Whether the thermostat says what the last press asked for. */
  let reported = () => false

  function refresh() {
    clearTimeout(timer)
    timer = undefined
    publish({})
    void read()
  }

  function observe(next: readonly Entry[], buttons: (entry: Entry) => readonly { pending: boolean; note: string }[]) {
    if (!active()) return
    entries = next.filter(entry => entry.kind === 'climate' && entry.group === 'climate')
    const busy: typeof adjusting = {}
    for (const entry of entries) {
      const { key } = entry
      const asked = adjusting[key]
      for (const { pending, note } of buttons(entry)) {
        if (pending) busy[key] = asked ?? report(entry)
        // "Not confirmed" or "No confirmation". A refusal has its own words, and a success has none.
        else if (asked && /confirm/.test(note)) late[key] = asked
      }
      if (late[key] !== report(entry)) delete late[key]
    }
    adjusting = busy
    publish(state)
    const key = entries.map(entry => entry.key + report(entry)).join()
    if (signature === key) return
    signature = key
    // Wait for both the ACK and a change in the submitted zone. An unrelated
    // update never releases a pending press. No inference about who changed it.
    if (state.pending) {
      if (timer !== undefined && reported()) refresh()
    } else void read()
  }

  async function press(entry: Entry, reading: Targets | Modes, action: Step | Mode) {
    const mode = 'targets' in reading
    // Only a key of the last answer acts, for the thermostat that it was read from.
    if (!active() || !state.ready || !entries.includes(entry) || adjusting[entry.key] || !matches(entry, reading) ||
      !state.zones.some(({ key, range, modes }) => key === entry.key && (range === reading || modes === reading)) ||
      !(mode ? action !== reading.mode && reading.choices.includes(action as Mode) : Object.hasOwn(reading.choices, action))) return
    const now = () => entries.find(({ key }) => key === entry.key) ?? entry
    // A mode change must report that exact mode. A range change still reads
    // back both endpoints whenever the original pair stops matching.
    reported = () => mode ? now().state === action : report(now()) !== report(entry)
    // Home Assistant asks an ecobee once, before it answers the command, and then at the next poll, three minutes on.
    // What did not come with the answer is therefore not worth waiting for with grey keys.
    const overdue = () => {
      if (!reported()) late[entry.key] = report(now())
      refresh()
    }
    publish({ pending: entry.key })
    try {
      const ack = await request('climate', opened!, { op: mode ? 'mode' : 'range', key: entry.key, revision: reading.revision, action })
      if (!active()) return
      if (!isObject(ack) || ack.status !== 'sent') throw new Error()
      if (reported()) return refresh()
      timer = setTimeout(overdue, 3000)
    } catch (error) {
      const why = error instanceof Error && error.message
      // Sent, but the answer took too long. With the link lost there is nothing to go on with.
      if (why === 'unconfirmed' && !closed && epoch() === opened) return overdue()
      close(why === 'conflict'
        ? 'The mode or target changed. Reopen Climate to adjust it.' : 'Change not confirmed. Check the thermostat.')
    }
  }

  return { observe, press, close, allowed: (entry: Entry) => !closed && entries.includes(entry) }
}
