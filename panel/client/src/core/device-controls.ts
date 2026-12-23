import { brightnessPercent, type Entry } from './view-model.ts'
import type { SessionState } from './session.ts'
import { isModel } from './protocol.ts'
import { tilting } from './tilting.ts'
import { bindGrants, playerReady, type Handle, type Playback, type Send } from './device-grants.ts'

interface Action {
  enabled: boolean
  pending: boolean
  note: string
}
interface Button extends Action {
  invoke(): void
}
type Access = 'lock' | 'unlock' | 'open_door' | 'close_door' | 'stop_door'
type Operation = Access | 'shade_open' | 'shade_close' | 'shade_stop' | 'play' | 'pause' | 'activate' | 'louder' | 'quieter' | 'tilt_open' | 'tilt_close'
export interface Adjustment extends Button {
  id: string
  label: string
}
/** One absolute reading a slider can move. Send its final value once, on release. */
/** `passing`: the device is on its way through `value`, so even that is a change. */
export type Level = Action & { value: number; steps?: number[]; passing?: boolean; invoke(value: number): void }
export interface DeviceControls {
  /** The display is connected and this room's readings are current. */
  live: boolean
  has(entry: Entry): boolean
  power(entry: Entry): Button | undefined
  level(entry: Entry): Level | undefined
  /** A speaker's volume as a whole percent. Zero is a level, not off. */
  volume(entry: Entry): Level | undefined
  action(entry: Entry, operation: Operation): Button | undefined
  adjustments(entry: Entry): Adjustment[]
  /** One granted operation by name, for the detail sheet's own controls. */
  handle(entry: Entry, operation: string, valid: boolean): Handle | undefined
  /** The pending action, then the next granted action or a disabled last result. */
  playback(entry: Entry): Playback | undefined
}

const lockButtons = [
  ['unlock', 'Unlock', 'lock-open', 'unlocked', 'unlocking'],
  ['lock', 'Lock', 'locks', 'locked', 'locking'],
] as const
const doorButtons = [
  ['close_door', 'Close', 'entry-down', 'closed', 'closing'],
  ['stop_door', 'Stop', 'entry-stop'],
  ['open_door', 'Open', 'entry-up', 'open', 'opening'],
] as const

/** What a command says when nobody answered it. A refusal has its own words. */
const SILENCE = new Set(['Not confirmed', 'No confirmation'])

// An observed direction can outlive the command or come from another panel.
// A local Stop takes precedence while both it and the original move are pending.
export function entryButtons(controls: DeviceControls | undefined, entry: Entry) {
  // The gateway omits attributes when a cover is offline. Keep the granted
  // Home row for failure feedback. ready() still requires a live garage class.
  const garage = entry.kind === 'cover' && (entry.attributes.device_class === 'garage' ||
    (entry.group === 'garage' && !entry.state))
  if (!controls?.has(entry) || (entry.kind !== 'lock' && !garage)) return
  const layout = entry.kind === 'lock' ? lockButtons : doorButtons
  const buttons = layout.map(([op, verb, icon, endpoint, motion]) => ({
    op, verb, icon, current: entry.state === endpoint, moving: (entry.pending ?? entry.state) === motion, action: controls.action(entry, op),
  }))
  const moving = buttons.find(b => b.moving)
  const stop = buttons.find(b => b.op === 'stop_door' && b.action?.pending)
  const pending = stop ?? buttons.find(b => b.action?.pending)
  const result = buttons.find(b => b.action?.note) ?? pending
  // The command gave up waiting, but the house has not: every display still reads Unlocking.
  const waits = entry.pending && moving && !pending && (!result || SILENCE.has(result.action!.note))
  const feedback = waits ? { verb: moving.verb, pending: !result, note: result ? 'Not confirmed yet' : '' } :
    result?.action && { verb: result.verb, pending: result.action.pending, note: result.action.note }
  // Never animate over a fault or a missing reading, or suggest reverse motion.
  const busy = moving ? stop ?? moving : buttons.some(b => b.current) ? pending : undefined
  return { buttons, next: buttons.find(b => b.action?.enabled), feedback, busy }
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

/**
 * What has a volume to show. A TV on an HDMI input says `on`. A speaker buffers between two
 * tracks and takes no level then, as the gateway has it: its keys wait and stay where they are.
 */
const SOUNDS = /^(playing|paused|idle|on|buffering)$/
/** It takes one step at a time and no level: a TV that plays through a sound bar. */
const stepped = ({ raw }: Entry) => isModel(raw?.details) && raw.details.steps === true

function volumeOf({ state, attributes }: Entry): number | null {
  const value = attributes.volume_level
  return SOUNDS.test(state ?? '') && typeof value === 'number' && value >= 0 && value <= 1
    ? Math.round(value * 100) : null
}

/** Mirror the gateway's finite set of fan speeds, rounded down to whole percents. */
function fanLevels(step: unknown): number[] | undefined {
  if (typeof step !== 'number' || !Number.isFinite(step) || step < 1 || step > 100) return
  const count = Math.round(100 / step)
  if (Math.abs(100 / count - step) > 0.00005) return
  return Array.from({ length: count }, (_, index) => Math.floor(100 * (index + 1) / count))
}

function ready({ state, attributes, raw }: Entry, op: Operation): boolean {
  const type = attributes.device_class
  switch (op) {
    case 'lock': return state === 'unlocked'
    case 'unlock': return state === 'locked'
    case 'open_door': return type === 'garage' && state === 'closed'
    case 'close_door': return type === 'garage' && state === 'open'
    case 'stop_door': return type === 'garage' && (state === 'opening' || state === 'closing')
    case 'play': case 'pause': return playerReady(state, op)
    case 'louder': case 'quieter': return SOUNDS.test(state ?? '') && attributes.volume_level !== (op === 'louder' ? 1 : 0)
    // A known, granted shade scene has no timestamp until its first activation.
    case 'activate': return !!state && state !== 'unavailable'
    case 'shade_open': {
      // HA also reports a stopped, partly raised shade as open.
      const position = attributes.current_position
      return state === 'closed' || state === 'closing' ||
        (state === 'open' && typeof position === 'number' && position > 0 && position < 100)
    }
    case 'shade_close': return state === 'open' || state === 'opening'
    // Shades moved by a scene report only where they end, so a moving one can say open.
    case 'shade_stop': return /^(open|clos)(ing|ed)?$/.test(state ?? '')
    // On its way a shade still reports the tilt it had. At rest near the end there is nothing left to turn.
    case 'tilt_open': case 'tilt_close': return isModel(raw?.details) && raw.details.tilting === true &&
      (/ing$/.test(state ?? '') || Math.abs(Number(raw.details.tilt) - (op === 'tilt_open' ? 100 : 0)) > 2)
  }
}

export function bindRoom(viewId: string, send: Send, steppedFans = false) {
  const binding = bindGrants(viewId, send)
  function update(state: SessionState, entries: readonly Entry[], grants: readonly string[]): DeviceControls {
    const { live, has, handle, playback } = binding.update(state, entries, grants)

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
        if (tilting(entry)) {
          button('tilt_open', 'device-tilt-open', 'Tilt Open')
          button('tilt_close', 'device-tilt-close', 'Tilt Close')
        }
      } else if (kind === 'media_player' || kind === 'climate') {
        const volume = kind === 'media_player'
        if (volume) {
          button('play', 'media-play', 'Play')
          button('pause', 'media-pause', 'Pause')
          if (stepped(entry)) {
            button('quieter', 'volume-down', 'down')
            button('louder', 'volume-up', 'up')
            return buttons
          }
        }
        const op = volume ? 'volume' : 'temperature'
        const value = volume ? attributes.volume_level : attributes.temperature
        const max = volume ? 100 : 40
        if (typeof value !== 'number' || !(volume ? SOUNDS : /^(heat|cool)$/).test(state ?? '')) return buttons
        // Climate wire steps are half-degrees above 60. Never guess a target
        // from a range, a reported current temperature or an unsupported mode.
        const source = volume ? Math.round(value * 100) : (value - 60) * 2
        if (!Number.isFinite(source) || source < 0 || source > max || (volume && (value < 0 || value > 1))) return buttons
        for (const delta of [-1, 1]) {
          // An off-grid observation moves to its nearest supported position in
          // the chosen direction; every submitted climate step stays integral.
          const next = Math.max(0, Math.min(max, volume ? source + delta * 5 :
            delta > 0 ? Math.floor(source) + 1 : Math.ceil(source) - 1))
          const a = handle(entry, op, next !== source && state !== 'buffering')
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
      live, has, handle, action, adjustments, playback,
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
      volume(entry) {
        const value = stepped(entry) ? null : volumeOf(entry)
        const a = handle(entry, 'volume', value !== null && entry.state !== 'buffering')
        if (!a || value === null) return
        const { enabled, pending, note } = a
        return { enabled, pending, note, value, invoke(percent) {
          if (Number.isInteger(percent) && percent >= 0 && percent <= 100 && percent !== value) a.submit({ percent })
        } }
      },
    }
  }
  return { update, clear: binding.clear }
}
