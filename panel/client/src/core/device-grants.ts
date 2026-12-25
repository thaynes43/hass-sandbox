import type { Entry } from './view-model.ts'
import type { Model } from './protocol.ts'
import { stops, supportsAction } from './commands.ts'
import { ENTRY, type FeedbackReason, type SessionState } from './session.ts'
import { ROOMS } from './router.ts'

export type Playback = {
  enabled: boolean
  pending: boolean
  note: string
  operation: 'play' | 'pause'
  invoke(): void
}

export function playerReady(state: Entry['state'], op: Playback['operation']) {
  return op === 'play' ? state === 'paused' || state === 'idle' : state === 'playing'
}

const messages: Record<FeedbackReason, string> = {
  interrupted: 'Interrupted', rejected: 'Change refused', timeout: 'No confirmation', error: 'Not confirmed',
  disconnected: 'Connection lost', unavailable: 'No confirmation',
}

/** `submit` says whether the command left: a handle from before a change sends nothing. */
export type Handle = { enabled: boolean; pending: boolean; note: string; submit(args: Model): boolean }

export type Send = (id: string, args: Model) => string | null
/** Whether this sends a garage door back that is on its way. */
export const turns = ({ also, state }: Entry, operation?: string) => operation === also && state !== 'open'
/** Nothing else is under way for this device, or only what this Stop or this way back ends. */
const free = ({ busy, again, entry }: Target, operation: string) =>
  busy.every(id => again.includes(id) ? id.endsWith('.' + operation) : stops(operation, id) && (/stop/.test(operation) || turns(entry, operation)))
// A shade on its way reports while a finger is on Stop. These commands name where it is to go or that it is to
// stay, whatever it reads, so a newer reading does not take the press back. A garage door's have other names.
const STEADY = /^(shade_(open|stop|close)|position)$/
// The gateway refuses these only when the device no longer offers just that: it changed under the finger.
const OFFERED = /^(key_|play$|pause$)/
type Target = { entry: Entry; epoch: number; operations: string[]; busy: string[]; again: readonly string[] }

/**
 * One binding per visible surface. Process every authoritative update, including
 * transitions within a single render. A held handle survives unrelated updates
 * only, but for the STEADY commands. The gateway owns authorization and confirmation.
 */
export function bindGrants(viewId: string, send: Send) {
  const home = viewId === 'home'
  const known = home || ROOMS.some(([slug]) => viewId === 'rooms/' + slug)
  let targets = new Map<string, Target>()

  function update(state: SessionState, entries: readonly Entry[], grants: readonly string[]) {
    const current = new Map<string, Target>()
    const live = known && state.viewId === viewId && state.requestedViewId === viewId &&
      state.phase === 'live' && state.controlsEnabled && !state.stale && state.available && !state.denied
    if (live && state.epoch !== null && state.model && grants.length) {
      const allowed = new Map<string, string[]>()
      for (const grant of grants) {
        const [key, op, extra] = grant.split('.')
        if (extra !== undefined) continue
        const list = allowed.get(key) ?? []
        list.push(op)
        allowed.set(key, list)
      }
      for (const entry of entries) {
        const { key, group, kind } = entry
        if (!/^item_[0-9a-f]{24}$/.test(key) || !Object.hasOwn(state.model, key)) continue
        const operations = allowed.get(key)?.filter(op => supportsAction(viewId, kind, group, op))
        if (!operations?.length) continue
        // A Stop or a way back may be in flight alongside one garage or shade motion. Any change
        // to that set must invalidate held handles, even while still busy.
        const busy = state.pendingActions.filter(id => id.startsWith(key + '.'))
        const again = state.again ?? []
        const prior = targets.get(key)
        // readView reuses an Entry until that particular model value changes.
        const unchanged = prior && prior.epoch === state.epoch && prior.entry === entry &&
          prior.operations.join() === operations.join() && prior.busy.join() === busy.join() && prior.again.join() === again.join()
        current.set(key, unchanged ? prior : { entry, epoch: state.epoch, operations, busy, again })
      }
    }
    targets = current

    function handle(entry: Entry, operation: string, valid: boolean): Handle | undefined {
      const target = current.get(entry.key)
      if (!target || target.entry !== entry || !target.operations.includes(operation)) return
      const id = entry.key + '.' + operation
      const pending = state.pendingActions.includes(id)
      const open = free(target, operation)
      const enabled = open && valid
      // A refused command never left for a door or a lock, and whoever pressed has to know that.
      const note = !open ? '' : state.feedback?.actionId === id ? state.feedback.reason === 'rejected' && OFFERED.test(operation) ?
        'Changed meanwhile · Try again' : state.feedback.reason === 'rejected' && ENTRY.test(operation) ?
        'Nothing was sent' : messages[state.feedback.reason] :
        state.activated === id ? 'Scene activated' : ''
      return {
        enabled, pending, note,
        submit(args: Model) {
          const now = targets.get(entry.key)
          return enabled && !!now && (now === target || (STEADY.test(operation) && now.epoch === target.epoch &&
            now.operations.includes(operation) && free(now, operation))) && !!send(id, args)
        },
      }
    }

    return {
      live,
      has: (entry: Entry) => current.get(entry.key)?.entry === entry,
      handle,
      playback(entry: Entry): Playback | undefined {
        if (entry.kind !== 'media_player') return
        // A player diff can change the next intent before the previous command resolves.
        // Keep its feedback even when the reverse operation has no grant.
        let next: Playback | undefined
        let failed: Playback | undefined
        for (const operation of ['play', 'pause'] as const) {
          const valid = playerReady(entry.state, operation)
          const a = handle(entry, operation, valid)
          if (!a) continue
          const button = { enabled: a.enabled, pending: a.pending, note: a.note, operation, invoke: () => a.submit({}) }
          if (a.pending) return button
          if (valid) next = button
          if (a.note) failed = button
        }
        if (failed) {
          const verb = failed.operation === 'play' ? 'Play' : 'Pause'
          return { ...(next ?? failed), note: `${verb} · ${failed.note}` }
        }
        return next
      },
    }
  }
  return { update, clear: () => targets.clear() }
}
