export type RouteKind = 'home' | 'room' | 'diagnostics'

export interface Route {
  /** Stable route ID. For Home and the rooms it is also the gateway view ID. */
  id: string
  /** Hash path without the leading `#/`. */
  path: string
  label: string
  kind: RouteKind
  /** Gateway view the route streams, or null for a route that only shows local state. */
  viewId: string | null
  /** Room slug, on room routes. */
  slug: string | null
}

/** The twelve areas, in rail order. Slugs are the gateway's and never change with a label. */
export const ROOMS: readonly (readonly [slug: string, label: string])[] = [
  ['shed', 'Shed'],
  ['front-yard', 'Front Yard'],
  ['back-yard', 'Back Yard'],
  ['driveway-garage', 'Driveway & Garage'],
  ['entrance', 'Entrance'],
  ['kitchen-dining', 'Kitchen & Dining'],
  ['living-room', 'Living Room'],
  ['study-foyer', 'Study & Foyer'],
  ['primary', 'Primary'],
  ['cloffice', 'Cloffice'],
  ['kids-bedrooms', 'Kids Bedrooms'],
  ['bed-bath-beyond', 'Bed, Bath, & Beyond'],
]

const HOME: Route = { id: 'home', path: '', label: 'Home', kind: 'home', viewId: 'home', slug: null }

export const ROUTES: readonly Route[] = [
  HOME,
  ...ROOMS.map(([slug, label]): Route => {
    const id = `rooms/${slug}`
    return { id, path: id, label, kind: 'room', viewId: id, slug }
  }),
  { id: 'diagnostics', path: 'diagnostics', label: 'Diagnostics', kind: 'diagnostics', viewId: null, slug: null },
]

/** Resolves a location hash. Anything unknown lands on Home. */
export function resolveRoute(hash: string): Route {
  const path = hash.replace(/^#\/?/, '').replace(/[?#].*$/, '').replace(/\/+$/, '')
  return ROUTES.find((route) => route.path === path) ?? HOME
}

export function hrefFor(routeId: string): string {
  const route = ROUTES.find((candidate) => candidate.id === routeId) ?? HOME
  return `#/${route.path}`
}
