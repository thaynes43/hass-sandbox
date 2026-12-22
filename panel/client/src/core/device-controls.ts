import { brightnessPercent, type Entry } from './view-model.ts'
import type { SessionState } from './session.ts'
import { bindGrants, playerReady, type Playback, type Send } from './device-grants.ts'

interface Action {
  enabled: boolean
  pending: boolean
  note: string
}
interface Button extends Action {
  invoke(): void
}
type Access = 'lock' | 'unlock' | 'open_door' | 'close_door'
type Operation = Access | 'shade_open' | 'shade_close' | 'shade_stop' | 'play' | 'pause' | 'activate'
export interface Adjustment extends Button {
  id: string
  label: string
}
export interface DeviceControls {
  has(entry: Entry): boolean
  power(entry: Entry): Button | undefined
  level(entry: Entry): (Action & { value: number; steps?: number[]; invoke(value: number): void }) | undefined
  action(entry: Entry, operation: Operation): Button | undefined
  adjustments(entry: Entry): Adjustment[]
  /** The pending action, then the next granted action or a disabled last result. */
  playback(entry: Entry): Playback | undefined
  /** An exact volume, as a whole percent. */
  volume(entry: Entry): (Action & { value: number; invoke(percent: number): void }) | undefined
}

export const entryVerbs = { lock: 'Lock', unlock: 'Unlock', open_door: 'Open', close_door: 'Close' }

// Motion or a new endpoint can reverse the next intent before the result arrives.
// Read both exact grants for this entry, without returning a second command handle.
export function entryFeedback(controls: DeviceControls | undefined, entry: Entry) {
  const operations: Access[] = entry.kind === 'lock' ? ['lock', 'unlock'] : ['open_door', 'close_door']
  for (const operation of operations) {
    const action = controls?.action(entry, operation)
    if (action?.pending || action?.note) {
      return { verb: entryVerbs[operation], pending: action.pending, note: action.note }
    }
  }
}

function levelOf(entry: Entry): number | null {
  if (entry.state === 'off') return 0
  if (entry.state !== 'on') return null
  const lamp = entry.kind === 'light'
  const value = lamp ? entry.attributes.brightness : entry.attributes.percentage
  const max = lamp ? 255 : 100
  return typeof value === 'number' && Number.isInteger(value) && value > 0 && value <= max
    ? (lamp ? brightnessPercent(value) : value) : null
}

/** Mirror the gateway's finite set of fan speeds, rounded down to whole percents. */
function fanLevels(step: unknown): number[] | undefined {
  if (typeof step !== 'number' || !Number.isFinite(step) || step < 1 || step > 100) return
  const count = Math.round(100 / step)
  if (Math.abs(100 / count - step) > 0.00005) return
  return Array.from({ length: count }, (_, index) => Math.floor(100 * (index + 1) / count))
}

/** The reported volume of a player that takes one. A missing or invalid level is never read as zero. */
function volumeOf({ kind, state, attributes }: Entry): number | null {
  const value = attributes.volume_level
  return kind === 'media_player' && (state === 'playing' || state === 'paused' || state === 'idle') &&
    typeof value === 'number' && value >= 0 && value <= 1 ? Math.round(value * 100) : null
}

function ready({ state, attributes }: Entry, op: Operation): boolean {
  const type = attributes.device_class
  switch (op) {
    case 'lock': return state === 'unlocked'
    case 'unlock': return state === 'locked'
    case 'open_door': return type === 'garage' && state === 'closed'
    case 'close_door': return type === 'garage' && state === 'open'
    case 'play': case 'pause': return playerReady(state, op)
    // A known, granted shade scene has no timestamp until its first activation.
    case 'activate': return !!state && state !== 'unavailable'
    case 'shade_open': {
      // HA also reports a stopped, partly raised shade as open.
      const position = attributes.current_position
      return state === 'closed' || state === 'closing' ||
        (state === 'open' && typeof position === 'number' && position > 0 && position < 100)
    }
    case 'shade_close': return state === 'open' || state === 'opening'
    case 'shade_stop': return state === 'opening' || state === 'closing'
  }
}

export function bindRoom(viewId: string, send: Send, steppedFans = false) {
  const binding = bindGrants(viewId, send)
  function update(state: SessionState, entries: readonly Entry[], grants: readonly string[]): DeviceControls {
    const { has, handle, playback } = binding.update(state, entries, grants)

    function action(entry: Entry, operation: Operation): Button | undefined {
      if (operation.startsWith('shade_') && ['garage', 'door', 'gate'].includes(String(entry.attributes.device_class))) return
      const a = handle(entry, operation, ready(entry, operation))
      if (a) return { enabled: a.enabled, pending: a.pending, note: a.note, invoke: () => a.submit({}) }
    }

    function adjustments(entry: Entry): Adjustment[] {
      const buttons: Adjustment[] = []
      function button(op: Operation, id: string, label: string) {
        const a = action(entry, op)
        if (a) buttons.push({ ...a, id, label })
      }
      const { attributes, kind, state } = entry
      if (kind === 'scene') {
        button('activate', 'scene-activate', 'Activate scene')
      } else if (kind === 'cover') {
        button('shade_open', 'device-open', 'Open')
        button('shade_stop', 'device-stop', 'Stop')
        button('shade_close', 'device-close', 'Close')
      } else if (kind === 'media_player' || kind === 'climate') {
        const volume = kind === 'media_player'
        if (volume) {
          button('play', 'media-play', 'Play')
          button('pause', 'media-pause', 'Pause')
        }
        const op = volume ? 'volume' : 'temperature'
        const value = volume ? attributes.volume_level : attributes.temperature
        const max = volume ? 100 : 40
        if (typeof value !== 'number' || !(volume ? ['playing', 'paused', 'idle'] : ['heat', 'cool']).includes(state ?? '')) return buttons
        // Climate wire steps are half-degrees above 60. Never guess a target
        // from a range, a reported current temperature or an unsupported mode.
        const source = volume ? Math.round(value * 100) : (value - 60) * 2
        if (!Number.isFinite(source) || source < 0 || source > max || (volume && (value < 0 || value > 1))) return buttons
        for (const delta of [-1, 1]) {
          // An off-grid observation moves to its nearest supported position in
          // the chosen direction; every submitted climate step stays integral.
          const next = Math.max(0, Math.min(max, volume ? source + delta * 5 :
            delta > 0 ? Math.floor(source) + 1 : Math.ceil(source) - 1))
          const a = handle(entry, op, next !== source)
          if (!a) continue
          buttons.push({
            id: op + (delta > 0 ? '-up' : '-down'),
            label: !volume && !Number.isInteger(source) ? `${60 + next / 2}°` :
              (delta > 0 ? '+' : '−') + (volume ? '5%' : '0.5°'),
            enabled: a.enabled, pending: a.pending, note: a.note,
            invoke: () => a.submit(volume ? { percent: next } : { step: next }),
          })
        }
      }
      return buttons
    }

    return {
      has, action, adjustments, playback,
      volume(entry) {
        const value = volumeOf(entry)
        const a = value === null ? undefined : handle(entry, 'volume', true)
        if (!a || value === null) return
        const { enabled, pending, note } = a
        return { enabled, pending, note, value, invoke(percent) {
          if (Number.isInteger(percent) && percent >= 0 && percent <= 100 && percent !== value) a.submit({ percent })
        } }
      },
      power(entry) {
        const a = handle(entry, 'set', entry.state === 'on' || entry.state === 'off')
        if (!a) return
        const { enabled, pending, note } = a
        return { enabled, pending, note, invoke: () => a.submit({ on: entry.state !== 'on' }) }
      },
      level(entry) {
        const value = levelOf(entry)
        const a = handle(entry, 'level', value !== null)
        if (!a || value === null) return
        const stepped = steppedFans && entry.kind === 'fan'
        const steps = stepped ? fanLevels(entry.attributes.percentage_step) : undefined
        if (stepped && (!steps || (value !== 0 && !steps.includes(value)))) return
        const { enabled, pending, note } = a
        return { enabled, pending, note, value, steps, invoke(percent) {
          if (Number.isInteger(percent) && percent >= 1 && percent <= 100 && percent !== value &&
            (!steps || steps.includes(percent))) a.submit({ percent })
        } }
      },
    }
  }
  return { update, clear: binding.clear }
}
