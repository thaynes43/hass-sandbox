import { brightnessPercent, type Entry } from './view-model.ts'
import type { FeedbackReason, SessionState } from './session.ts'
import { ROOMS } from './router.ts'
import type { Model } from './protocol.ts'

interface Action {
  enabled: boolean
  pending: boolean
  note: string
}
export interface DeviceControls {
  power(entry: Entry): (Action & { invoke(): void }) | undefined
  level(entry: Entry): (Action & { value: number; invoke(value: number): void }) | undefined
}

const messages: Record<FeedbackReason, string> = {
  rejected: 'Change refused', timeout: 'No confirmation', error: 'Change failed',
  disconnected: 'Connection lost', unavailable: 'No confirmation',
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

type Send = (id: string, args: Model) => string | null
type Target = { entry: Entry; epoch: number; power: boolean; level: boolean; busy: boolean }

/**
 * One binding per mounted room. The caller supplies each authoritative update,
 * including transitions that occur in a single render. Handles captured at
 * pointer-down remain valid across unrelated updates only. The gateway owns
 * authorization and confirmation. No control exists without an exact grant.
 */
export function bindRoom(viewId: string, send: Send) {
  const room = ROOMS.some(([slug]) => viewId === 'rooms/' + slug)
  let targets = new Map<string, Target>()

  function update(state: SessionState, entries: readonly Entry[], grants: readonly string[]): DeviceControls {
    const current = new Map<string, Target>()
    const allowed = new Set(grants)
    const live = room && state.viewId === viewId && state.requestedViewId === viewId &&
      state.phase === 'live' && state.controlsEnabled && !state.stale && state.available && !state.denied
    if (live && state.epoch !== null && state.model) {
      for (const entry of entries) {
        const { key, group, kind } = entry
        if (!/^item_[0-9a-f]{24}$/.test(key) || !Object.hasOwn(state.model, key) ||
            !((kind === 'light' && group === 'lights') || (kind === 'fan' && group === 'fans'))) continue
        const power = allowed.has(key + '.set')
        const level = allowed.has(key + '.level')
        if (!power && !level) continue
        const busy = state.pendingActions.includes(key + '.set') || state.pendingActions.includes(key + '.level')
        const prior = targets.get(key)
        // readView reuses an Entry until that particular model value changes.
        const unchanged = prior && prior.epoch === state.epoch && prior.entry === entry &&
          prior.power === power && prior.level === level && prior.busy === busy
        current.set(key, unchanged ? prior : { entry, epoch: state.epoch, power, level, busy })
      }
    }
    targets = current

    function action(entry: Entry, operation: 'set' | 'level') {
      const target = current.get(entry.key)
      if (!target || target.entry !== entry || !(operation === 'set' ? target.power : target.level)) return
      const id = entry.key + '.' + operation
      const pending = state.pendingActions.includes(id)
      const enabled = !target.busy && (entry.state === 'on' || entry.state === 'off')
      const note = !target.busy && state.feedback?.actionId === id ? messages[state.feedback.reason] : ''
      return {
        enabled, pending, note,
        submit(args: Model) {
          if (enabled && targets.get(entry.key) === target) send(id, args)
        },
      }
    }
    return {
      power(entry) {
        const a = action(entry, 'set')
        if (!a) return
        const { enabled, pending, note } = a
        return { enabled, pending, note, invoke: () => a.submit({ on: entry.state !== 'on' }) }
      },
      level(entry) {
        const a = action(entry, 'level')
        const value = levelOf(entry)
        if (!a || value === null) return
        const { enabled, pending, note } = a
        return { enabled, pending, note, value, invoke(percent) {
          if (Number.isInteger(percent) && percent >= 1 && percent <= 100 && percent !== value) a.submit({ percent })
        } }
      },
    }
  }
  return { update, clear: () => targets.clear() }
}
