import { describe, type AttributeValue, type Entry, type Tone } from './view-model.ts'

/**
 * What one media player reports, for the now-playing board. Read only: the
 * entry's own state and its approved title, artist and volume fields. A field
 * that was not sent, or is not what the contract says, is left empty and
 * never filled in.
 */
export type PlayStatus = 'playing' | 'paused' | 'idle' | 'unavailable' | 'unknown' | 'other'

export interface NowPlaying {
  /** Other is any reported state that is not named here, such as off or standby. */
  status: PlayStatus
  /** The state in a word, as the player reported it. */
  state: string
  /** Empty unless the player is playing, paused or buffering and sent one. */
  title: string
  artist: string
  /** A whole percent, or empty when no level between 0 and 1 was sent. */
  volume: string
  tone: Tone
}

const NAMED: readonly string[] = ['playing', 'paused', 'idle', 'unknown']

function line(value: AttributeValue | undefined): string {
  return typeof value === 'string' ? value.replace(/\s+/g, ' ').trim() : ''
}

export function nowPlaying(entry: Entry): NowPlaying {
  const { state, attributes: a } = entry
  const reading = describe(entry, 0)
  // A state with no word in it says nothing: it is unknown, never idle.
  const word = reading.value.trim()
  const status: PlayStatus =
    state === null || state === 'unavailable' ? 'unavailable' : !word ? 'unknown' : NAMED.includes(state) ? (state as PlayStatus) : 'other'
  const absent = status === 'unavailable' || status === 'unknown'
  // A title a player still carries after it stopped is not what is playing.
  const track = status === 'playing' || status === 'paused' || state === 'buffering'
  const level = a.volume_level
  return {
    status,
    state: word || 'Unknown',
    title: track ? line(a.media_title) : '',
    artist: track ? line(a.media_artist) : '',
    volume: !absent && typeof level === 'number' && level >= 0 && level <= 1 ? `${Math.round(level * 100)}%` : '',
    tone: absent ? 'na' : reading.tone,
  }
}
