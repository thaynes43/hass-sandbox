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

/** A field of the form, as the gateway describes it. Without a `kind` it is one line of text. */
export interface Field {
  key: string
  label: string
  kind?: 'number' | 'date' | 'checkbox'
  required?: boolean
  off?: boolean
  wide?: boolean
  hint?: string
  example?: string
  max?: number
  length?: number
  /** What counts if the settings do not name it. */
  none?: number | boolean
  /** The field only counts while this one is on. */
  with?: string
  /** What may be chosen, and nothing else. */
  choices?: [string, string][]
  /** Where suggestions come from. */
  from?: 'albums' | 'aliases'
}

/** The fields of a filter with each source, those of the preferences, and the words around them. */
export type Form = Record<Filter['selection'] | 'preferences' | 'places', Field[]>
  & { most: { aliases: number; people: number }; words: Record<string, string> }

export interface Settings {
  config: Config
  /** An older gateway sends none. */
  form?: Form
  revision: string
  viewer: { paused: boolean; interval: number; resume: number }
  status: 'idle' | 'fetching' | 'error'
  /** The last fetch: its time as Home reports it, and what it used, in words. */
  fetched: { at: string | null; text: string }
  active: number
  people: string[]
  albums: string[]
  empty: string[]
  /** What became of the settings a `check` told: they are the saved ones, or somebody else has saved others. */
  draft?: 'made' | 'taken'
}

/** `check` changes nothing. What was typed for another source stays in the form, and the gateway leaves it out. */
export type Command = { op: 'save' | 'check'; config: Config; revision: string }
  | { op: 'fetch'; index: number; revision: string }
  | { op: 'refresh' }
  | { op: 'interval' | 'resume'; seconds: number }

export const messages: Record<number, string> = {
  400: 'Check the filter names, sources, dates and numbers before saving.',
  409: 'Settings changed elsewhere. Reload before saving.',
  422: 'Change refused. Reload to check the frame.',
  429: 'Busy. Try again.',
  504: 'Change unconfirmed. Reload to check the frame.',
}

// Only opened on demand. Never put people, filters or locations in the URL or device storage.
export async function photoSettings(epoch: number, signal: AbortSignal, body?: Command): Promise<Settings> {
  const headers = new Headers({ 'X-Panel-Epoch': String(epoch) })
  if (body) headers.set('Content-Type', 'application/json')
  const response = await fetch('./assets/photo-settings', {
    method: body ? 'POST' : 'GET', headers, body: body && JSON.stringify(body),
    mode: 'same-origin', redirect: 'error', cache: 'no-store', signal,
  })
  if (!response.ok) throw new Error('refused', { cause: response.status })
  return response.json()
}
