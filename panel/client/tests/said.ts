import { readFileSync } from 'node:fs'

// A row as the gateway sends it. Its words are made there, so a test that draws them takes them from a file:
// a thermostat's (`climate_reading`) from climate-words.json, any other row's (`row_words`) from row-words.json,
// where the list for its sheet (`row_facts`) stands too.
// gateway/tests/test_climate_words.py and test_row_words.py hold every line of the two files against the gateway: for a
// new case, add its row there with empty words, and that test prints the ones to fill in.
interface Row {
  label: string; group?: string; kind: string; state: string | null; attributes: Readonly<Record<string, unknown>>; details?: object
  photoFilter?: string; schoolCard?: unknown; lastFetch?: string
}
interface Thermostat extends Pick<Row, 'state' | 'attributes'> { words: { tile: object; glance: object; sheet: object } }
interface Case extends Row { words: { value: string; detail: string; tone: 'on' | 'idle' | 'na' } | null; facts?: string[][] }

const read = <T>(file: string) => JSON.parse(readFileSync(new URL(file, import.meta.url), 'utf8')) as T
/** The same text for the same content, in whatever order it was written. */
const name = (...parts: unknown[]) => JSON.stringify(parts, (_, value: unknown) =>
  value && typeof value === 'object' && !Array.isArray(value) ? Object.fromEntries(Object.entries(value).sort(([a], [b]) => a < b ? -1 : 1)) : value)
// Only a player says its label once more, beside the title.
const row = ({ label, group, kind, state, attributes, photoFilter, schoolCard, lastFetch }: Row) =>
  name(group, kind, state, attributes, photoFilter ?? '', schoolCard ?? '', lastFetch ?? '', kind === 'media_player' ? label : '')
const THERMOSTATS = new Map(read<Thermostat[]>('climate-words.json').map(({ state, attributes, words }) => [name(state, attributes), words]))
const ROWS = new Map(read<Case[]>('row-words.json').map((each) => [row(each), each]))
// The display finds the words of these itself. The weather's are in weather-row.ts.
const OWN = ['timer', 'calendar', 'lock', 'cover', 'appdaemon', 'checker', 'dependency']

/** The row with the words for its state and attributes, and with its list where the file has one. */
export function said<T extends Row>(bare: T): T {
  const { words, facts } = ROWS.get(row(bare)) ?? {}
  const entry = facts ? { ...bare, facts } : bare
  if (entry.kind === 'climate') {
    const sheet = THERMOSTATS.get(name(entry.state ?? 'unavailable', entry.attributes))
    if (!sheet) throw new Error(`climate-words.json has no thermostat ${name(entry.state, entry.attributes)}`)
    return { ...entry, details: { ...entry.details, ...sheet, glance: { ...sheet.glance, label: entry.label } } }
  }
  if (words) return { ...entry, said: words }
  // A reading that is missing has words of its own only as a text.
  if (words === undefined && !OWN.includes(entry.kind) && ![null, 'unavailable', 'unknown'].includes(entry.state)) throw new Error(`row-words.json has no row ${row(entry)}`)
  return entry
}
