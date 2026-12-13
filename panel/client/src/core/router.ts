export type RouteKind = 'home' | 'rooms' | 'room' | 'feature' | 'diagnostics'

export interface Route {
  /** Stable route ID. */
  id: string
  /** Hash path without the leading `#/`. */
  path: string
  label: string
  kind: RouteKind
  /**
   * Gateway view the route streams. The fixture contract defines only `home`,
   * `rooms` and `rooms/kitchen`, so routes without a gateway view keep the
   * session on its current stream and render local fixture content.
   */
  viewId: string | null
  /** Shown on the navigation rail. */
  nav: boolean
}

export const ROUTES: readonly Route[] = [
  { id: 'home', path: '', label: 'Home', kind: 'home', viewId: 'home', nav: true },
  { id: 'rooms', path: 'rooms', label: 'Rooms', kind: 'rooms', viewId: 'rooms', nav: true },
  { id: 'room.kitchen', path: 'rooms/kitchen', label: 'Kitchen', kind: 'room', viewId: 'rooms/kitchen', nav: false },
  { id: 'feature.calendar', path: 'features/calendar', label: 'Calendar', kind: 'feature', viewId: null, nav: true },
  { id: 'feature.timers', path: 'features/timers', label: 'Timers', kind: 'feature', viewId: null, nav: true },
  { id: 'diagnostics', path: 'diagnostics', label: 'Diagnostics', kind: 'diagnostics', viewId: null, nav: true },
]

const HOME = ROUTES[0]

/** Resolves a location hash. Anything unknown lands on Home. */
export function resolveRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, '').replace(/[?#].*$/, '').replace(/\/+$/, '')
  return ROUTES.find((route) => route.path === path) ?? HOME
}

export function hrefFor(routeId: string): string {
  const route = ROUTES.find((candidate) => candidate.id === routeId) ?? HOME
  return `#/${route.path}`
}
