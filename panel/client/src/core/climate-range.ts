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
  adjusting?: string[]
  /** The `report` of each thermostat that took a change and has said nothing new since. */
  late?: string[]
  note?: string
}

const keyPattern = /^item_[a-f0-9]{24}$/
const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const target = (value: unknown): value is number => typeof value === 'number' && value >= 60 && value <= 80

function modes(value: unknown): value is Modes {
  if (!isObject(value)) return false
  const { mode, choices, targets, revision } = value
  return typeof revision === 'string' && /^[0-9a-f]{32}$/.test(revision) &&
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
    typeof revision !== 'string' || !/^[0-9a-f]{32}$/.test(revision) || !isObject(choices)) return false
  return Object.entries(choices).every(([name, next]) => {
    if (!target(next) || !Number.isInteger(next * 2)) return false
    const heat = name === 'lowDown' || name === 'lowUp'
    if (!heat && name !== 'highDown' && name !== 'highUp') return false
    const delta = (next - (heat ? low : high)) * (name.endsWith('Up') ? 1 : -1)
    return delta > 0 && delta <= 1 && (heat ? high - next : next - low) >= 2
  })
}

/** A malformed or ambiguous map never enables a control or moves a tile. */
export function readFloors(value: unknown): Floor[] | undefined {
  if (!isObject(value) || !Array.isArray(value.zones) || value.zones.length > 2) return
  const keys = new Set<string>()
  for (const zone of value.zones) {
    if (!isObject(zone) || !Array.isArray(zone.members) || zone.members.length > 6 ||
      (zone.range !== null && !targets(zone.range)) || (zone.modes != null && !modes(zone.modes))) return
    if (zone.modes && zone.range && (zone.modes.mode !== zone.range.mode || zone.modes.targets[0] !== null ||
      zone.modes.targets[1] !== zone.range.low || zone.modes.targets[2] !== zone.range.high)) return
    for (const key of [zone.key, ...zone.members]) {
      if (typeof key !== 'string' || !keyPattern.test(key) || keys.has(key)) return
      keys.add(key)
    }
  }
  return value.zones
}

export function matches(entry: Entry, reading: Targets | Modes): boolean {
  const a = entry.attributes
  const [single, low, high] = 'targets' in reading ? reading.targets : [null, reading.low, reading.high]
  return entry.kind === 'climate' && entry.group === 'climate' && entry.state === reading.mode &&
    (a.temperature ?? null) === single && (a.target_temp_low ?? null) === low && (a.target_temp_high ?? null) === high
}

/** What a thermostat says of its mode and targets. A command shows when this changes. */
export const report = ({ key, state, attributes: a }: Entry) =>
  JSON.stringify([key, state, a.temperature, a.target_temp_low, a.target_temp_high])

/**
 * The keys of one thermostat. Before the answer they stand in their places already, with what the last one said or
 * the usual modes. None of those can be pressed: the sheet draws them disabled, and a reading made up here is never
 * one of the session's own, which is all that `step` and `setMode` take.
 */
export function thermostatKeys(entry: Entry, { zones, ready }: ClimateState, allowed: boolean): { range?: Targets; modes?: Modes } {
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
  let adjusting: string[] = []
  let late: string[] = []
  /** What each thermostat said when its half-degree key was pressed. */
  const asked: Record<string, string> = {}
  let signature: string | undefined
  let reading = false
  let timer: ReturnType<typeof setTimeout> | undefined
  // A sensor that is drawn before its place is known would move. After three seconds that is better than no sensor.
  let placed = state.zones.length > 0
  let placer: ReturnType<typeof setTimeout> | undefined

  function publish(next: ClimateState) {
    state = { ...next, adjusting, late }
    show(state)
  }

  function close(note?: string) {
    if (closed) return
    closed = true
    clearTimeout(timer)
    clearTimeout(placer)
    publish({ ready: false, zones: state.zones, note })
  }

  function active() {
    if (!closed && epoch() !== opened) close()
    return !closed
  }

  async function read() {
    if (opened === undefined || !active() || reading || state.pending) return
    const before = signature
    reading = true
    const placing = !placed && entries.length > 0
    if (placing) placer ??= setTimeout(() => { placed = true; publish({ ...state, placing: false }) }, 3000)
    publish({ ...state, ready: false, placing })
    try {
      const zones = readFloors(await request('climate', opened, { op: 'read' }))
      if (!active()) return
      if (!zones) return close('Climate controls unavailable.')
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

  let pending: Targets | Mode | undefined
  function reported() {
    const current = entries.find(entry => entry.key === state.pending)
    // A mode change must report that exact mode. A range change still reads
    // back both endpoints whenever the original pair stops matching.
    return typeof pending === 'string' ? current?.state === pending : pending && (!current || !matches(current, pending))
  }

  function refresh() {
    clearTimeout(timer)
    timer = undefined
    pending = undefined
    publish({ zones: state.zones, ready: false })
    void read()
  }

  /**
   * Home Assistant asks an ecobee once, before it answers the command, and then at the next poll, three minutes on.
   * What did not come with the answer is therefore not worth waiting for with grey keys.
   */
  function overdue(entry: Entry) {
    late = [...late, report(entry)]
    refresh()
  }

  function observe(next: readonly Entry[], buttons: (entry: Entry) => readonly { pending: boolean; note: string }[] = () => []) {
    if (!active()) return
    entries = next.filter(entry => entry.kind === 'climate' && entry.group === 'climate')
    const busy: string[] = []
    for (const entry of entries) {
      const { key } = entry
      const keys = buttons(entry)
      if (keys.some(button => button.pending)) {
        busy.push(key)
        asked[key] ??= report(entry)
      } else if (asked[key]) {
        // "Not confirmed" or "No confirmation". A refusal has its own words, and a success has none.
        if (keys.some(button => /confirm/.test(button.note))) late = [...late, asked[key]]
        delete asked[key]
      }
    }
    const reports = entries.map(report)
    late = late.filter(said => reports.includes(said))
    if (busy.join() !== adjusting.join()) {
      adjusting = busy
      publish(state)
    }
    const key = reports.join()
    if (signature === key) return
    signature = key
    // Wait for both the ACK and a change in the submitted zone. An unrelated
    // update never releases a pending press. No inference about who changed it.
    if (state.pending) {
      if (timer !== undefined && reported()) refresh()
    } else void read()
  }

  function step(entry: Entry, range: Targets, action: Step) {
    if (state.zones.find(zone => zone.key === entry.key)?.range !== range ||
      !Object.hasOwn(range.choices, action)) return
    return submit(entry, range, action, range)
  }

  function setMode(entry: Entry, modes: Modes, action: Mode) {
    if (state.zones.find(zone => zone.key === entry.key)?.modes !== modes ||
      action === modes.mode || !modes.choices.includes(action)) return
    return submit(entry, modes, action, action)
  }

  async function submit(entry: Entry, reading: Targets | Modes, action: Step | Mode, expected: Targets | Mode) {
    if (opened === undefined || !active() || !state.ready || !entries.includes(entry) ||
      adjusting.includes(entry.key) || !matches(entry, reading)) return
    pending = expected
    const op = typeof pending === 'string' ? 'mode' : 'range'
    publish({ zones: state.zones, ready: false, pending: entry.key })
    try {
      const ack = await request('climate', opened, { op, key: entry.key, revision: reading.revision, action })
      if (!active()) return
      if (!isObject(ack) || ack.status !== 'sent') return close('Change not confirmed.')
      if (reported()) return refresh()
      timer = setTimeout(overdue, 3000, entry)
    } catch (error) {
      const why = error instanceof Error && error.message
      // Sent, but the answer took too long. With the link lost there is nothing to go on with.
      if (why === 'unconfirmed' && !closed && epoch() === opened) return overdue(entry)
      close(why === 'conflict'
        ? 'The mode or target changed. Reopen Climate to adjust it.' : 'Change not confirmed. Check the thermostat.')
    }
  }

  return { observe, step, setMode, close, allowed: (entry: Entry) => !closed && entries.includes(entry) }
}
