import type { SessionState } from './session.ts'

/** Why a view has nothing to show yet. Each is a state of the link, never of the house. */
export type PaneKind = 'connecting' | 'offline' | 'unauthorized'

type Link = Pick<SessionState, 'denied' | 'stale' | 'phase' | 'available'>

export function paneKind(state: Link): PaneKind {
  return state.denied ? 'unauthorized' : state.stale ? 'offline' : 'connecting'
}

/** Heading and one sentence for a view that has no data. It never offers stand-in content. */
export function paneText(kind: PaneKind, label: string): [heading: string, body: string] {
  switch (kind) {
    case 'unauthorized':
      return [
        'This display is not signed in',
        'Ask whoever looks after the panel to sign this display in. It will connect by itself afterwards.',
      ]
    case 'offline':
      return ['The panel cannot reach the house', `It keeps trying. ${label} will appear by itself when the connection is back.`]
    case 'connecting':
      return ['Connecting', `${label} will appear as soon as the house answers.`]
  }
}

/** The header notice while values are on screen but may be old, or null when they are current. */
export function bannerText(state: Link): string | null {
  if (state.denied) return 'This display is signed out. Values are out of date.'
  if (state.stale) return 'Reconnecting. Values may be out of date.'
  if (state.phase === 'live' && !state.available) return 'Home Assistant is not answering. Values may be out of date.'
  return null
}
