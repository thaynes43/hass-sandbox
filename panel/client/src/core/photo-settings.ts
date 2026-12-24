export interface Filter {
  name: string
  selection: 'search' | 'album' | 'all_photos'
  paused?: boolean
  randomize?: boolean
  album_name?: string
  search_query?: string
  search_pool_size?: number
  people?: string[]
  location?: string
  taken_after?: string
  taken_before?: string
  recurring_date_ranges?: { start: string; end?: string }[]
  favorites_only?: boolean
  rating?: number
}

export interface Config {
  filters: Filter[]
  num_photos: number
  update_interval_minutes: number
  people_cutoff: number
  show_favorite_people_only: boolean
  favorite_people: string[]
  location_aliases: Record<string, { city?: string; state?: string; country?: string }>
  download_quality: string
}

export interface Settings {
  config: Config
  revision: string
  viewer: { paused: boolean; interval: number; resume: number }
  status: 'idle' | 'fetching' | 'error'
  /** The last fetch: its time as Home reports it, and what it used, in words. */
  fetched: { at: string | null; text: string }
  active: number
  people: string[]
  albums: string[]
  empty: string[]
}

export type Command = { op: 'save'; config: Config; revision: string }
  | { op: 'fetch'; index: number; revision: string }
  | { op: 'refresh' }
  | { op: 'interval' | 'resume'; seconds: number }

export const messages: Record<number, string> = {
  400: 'Check the filter names, sources, dates and numbers before saving.',
  409: 'Settings changed elsewhere. Reload before saving.',
  422: 'Change refused. Reload to check the frame.',
  429: 'Busy. Try again.',
  503: 'Photo settings are unavailable.',
  504: 'Change unconfirmed. Reload to check the frame.',
}

// Switching source and switching back preserves typed criteria until Save.
function forSave(filter: Filter): Filter {
  const next = { ...filter }
  if (next.selection !== 'search') {
    delete next.search_query
    delete next.search_pool_size
  }
  if (next.selection !== 'album') delete next.album_name
  if (next.selection === 'all_photos') delete next.randomize
  return next
}

// What the gateway leaves out of its answer.
const USUAL: Record<string, unknown> = { paused: false, favorites_only: false, randomize: true, search_pool_size: 250 }

/** Whether two settings are the same for the gateway, which reports them without what is usual and in an order of its own. */
export function same(one: Config, other: Config): boolean {
  const [a, b] = [one, other].map(config => JSON.stringify({ ...config, filters: config.filters.map(forSave) }, (key, value) =>
    value === null || value === USUAL[key] || (Array.isArray(value) && !value.length) ? undefined
      : typeof value === 'object' && !Array.isArray(value) ? Object.fromEntries(Object.entries(value).sort()) : value))
  return a === b
}

// Only opened on demand. Never put people, filters or locations in the URL or device storage.
export async function photoSettings(epoch: number, signal: AbortSignal, body?: Command): Promise<Settings | null> {
  if (body?.op === 'save') body = { ...body, config: { ...body.config, filters: body.config.filters.map(forSave) } }
  const headers = new Headers({ 'X-Panel-Epoch': String(epoch) })
  if (body) headers.set('Content-Type', 'application/json')
  const response = await fetch('./assets/photo-settings', {
    method: body ? 'POST' : 'GET', headers, body: body && JSON.stringify(body),
    mode: 'same-origin', redirect: 'error', cache: 'no-store', signal,
  })
  if ([403, 404].includes(response.status)) return null
  if (!response.ok) throw new Error(messages[response.status] || 'Photo settings are unavailable.', { cause: response.status })
  return response.json()
}
