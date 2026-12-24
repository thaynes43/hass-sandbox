import { readFileSync } from 'node:fs'

// A thermostat as the gateway sends it. Its words are made there (`climate_reading`), so a test that draws them takes
// them from climate-words.json. gateway/tests/test_climate_words.py holds every line of that file against the gateway:
// for a new case, add its state and attributes there with empty words, and that test prints the ones to fill in.
interface Row { label: string; kind: string; state: string | null; attributes: Readonly<Record<string, unknown>>; details?: object }
interface Words { tile: object; glance: object; sheet: object }

const name = (state: string | null, attributes: Row['attributes']) =>
  JSON.stringify([state ?? 'unavailable', Object.entries(attributes).sort(([a], [b]) => a < b ? -1 : 1)])
const CASES = new Map((JSON.parse(readFileSync(new URL('climate-words.json', import.meta.url), 'utf8')) as (Pick<Row, 'state' | 'attributes'> & { words: Words })[])
  .map(({ state, attributes, words }) => [name(state, attributes), words]))

/** The row with the words for its state and attributes. Any other kind stays as it is. */
export function said<T extends Row>(row: T): T {
  if (row.kind !== 'climate') return row
  const words = CASES.get(name(row.state, row.attributes))
  if (!words) throw new Error(`climate-words.json has no thermostat ${name(row.state, row.attributes)}`)
  return { ...row, details: { ...row.details, ...words, glance: { ...words.glance, label: row.label } } }
}
