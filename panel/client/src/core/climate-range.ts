import type { Entry } from './view-model.ts'

export const endpoints = [
  { label: 'Heat', down: 'lowDown', up: 'lowUp' },
  { label: 'Cool', down: 'highDown', up: 'highUp' },
] as const
export type Step = (typeof endpoints)[number]['down' | 'up']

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
}

export interface ClimateState {
  zones: Floor[]
  ready: boolean
  pending?: string
  note?: string
}

const keyPattern = /^item_[a-f0-9]{24}$/
const isObject = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value)
const target = (value: unknown): value is number => typeof value === 'number' && value >= 60 && value <= 80

function targets(value: unknown): value is Targets {
  if (!isObject(value)) return false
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
      (zone.range !== null && !targets(zone.range))) return
    for (const key of [zone.key, ...zone.members]) {
      if (typeof key !== 'string' || !keyPattern.test(key) || keys.has(key)) return
      keys.add(key)
    }
  }
  return value.zones
}

export function matches(entry: Entry, range: Targets): boolean {
  const a = entry.attributes
  return entry.kind === 'climate' && entry.group === 'climate' && entry.state === range.mode &&
    a.temperature == null && a.target_temp_low === range.low && a.target_temp_high === range.high
}

type Request = (name: string, epoch: number, body: Record<string, unknown>) => Promise<unknown>

/** One lifetime per open sheet. Only the projected entries supply displayed readings. */
export function climateSession(epoch: () => number | undefined, request: Request, show: (state: ClimateState) => void) {
  const opened = epoch()
  let closed = opened === undefined
  let state: ClimateState = { ready: false, zones: [] }
  let entries: readonly Entry[] = []
  let signature: string | undefined
  let reading = false
  let timer: ReturnType<typeof setTimeout> | undefined

  function publish(next: ClimateState) {
    state = next
    show(next)
  }

  function close(note?: string) {
    if (closed) return
    closed = true
    clearTimeout(timer)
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
    publish({ ...state, ready: false })
    try {
      const zones = readFloors(await request('climate', opened, { op: 'read' }))
      if (!active()) return
      if (!zones) return close('Climate controls unavailable.')
      reading = false
      if (before !== signature) return void read()
      publish({ zones, ready: true })
    } catch {
      close('Climate controls unavailable.')
    }
  }

  let pending: { key: string; range: Targets } | undefined
  function changed() {
    const current = pending
    return current && !entries.some(entry => entry.key === current.key && matches(entry, current.range))
  }

  function refresh() {
    clearTimeout(timer)
    timer = undefined
    pending = undefined
    publish({ zones: state.zones, ready: false })
    void read()
  }

  function observe(next: readonly Entry[]) {
    if (!active()) return
    entries = next.filter(entry => entry.kind === 'climate' && entry.group === 'climate')
    const key = JSON.stringify(entries.map(({ key, state, attributes: a }) =>
      [key, state, a.temperature, a.target_temp_low, a.target_temp_high]))
    if (signature === key) return
    signature = key
    // Wait for both the ACK and a change in the submitted zone. An unrelated
    // update never releases a pending press. No inference about who changed it.
    if (state.pending) {
      if (timer !== undefined && changed()) refresh()
    } else void read()
  }

  async function step(entry: Entry, range: Targets, action: Step) {
    if (opened === undefined || !active() || !state.ready || !entries.includes(entry) ||
      !matches(entry, range) || state.zones.find(zone => zone.key === entry.key)?.range !== range ||
      !Object.hasOwn(range.choices, action)) return
    pending = { key: entry.key, range }
    publish({ zones: state.zones, ready: false, pending: entry.key })
    try {
      const ack = await request('climate', opened, { op: 'range', key: entry.key, revision: range.revision, action })
      if (!active()) return
      if (!isObject(ack) || ack.status !== 'sent') return close('Change not confirmed.')
      if (changed()) return refresh()
      timer = setTimeout(() => close('Change not confirmed. Check the thermostat.'), 3000)
    } catch (error) {
      close(error instanceof Error && error.message === 'conflict'
        ? 'The target changed. Reopen Climate to adjust it.' : 'Change not confirmed. Check the thermostat.')
    }
  }

  return { observe, step, close, allowed: (entry: Entry) => !closed && entries.includes(entry) }
}
