import type { Player } from './music-sheet.ts'
import type { Entry } from './view-model.ts'

/**
 * The speaker as Home itself knows it, until the gateway has been asked. With `acts`, its
 * state says which controls to draw as usable. The gateway has the last word on every press.
 */
export function restingPlayer({ key, label, state, attributes: { volume_level: level }, muted }: Entry, acts: boolean): Player {
  const track = state === 'playing' || state === 'paused'
  const actions: Player['actions'] = []
  if (acts && (track || state === 'idle' || state === 'on')) {
    if (track) actions.push('previous', 'next')
    if (state !== 'on') actions.push(state === 'playing' ? 'pause' : 'play')
    if (typeof level === 'number') actions.push('volume')
    // Home is only told of a speaker that is muted.
    actions.push(muted ? 'unmute' : 'mute')
  }
  return {
    id: '', home: key, revision: '', label, state: state ?? 'unavailable', title: null, artist: null, actions,
    percent: typeof level === 'number' ? Math.round(level * 100) : null, muted: muted ?? null,
  }
}

/** The whole percentage under a finger on a slider, or NaN when there is no width to measure. */
export function levelAt(track: { getBoundingClientRect(): { left: number; width: number } }, x: number): number {
  const { left, width } = track.getBoundingClientRect()
  return width > 0 ? Math.max(0, Math.min(100, Math.round(100 * (x - left) / width))) : NaN
}
