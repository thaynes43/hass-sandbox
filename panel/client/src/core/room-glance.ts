import { accessState, describe, numeric, trim, withUnit, type AttributeValue, type Entry, type Tone } from './view-model.ts'

/** The facts in a room's header. Only the room view needs them, so they load with it. */
type Gauge = 'illuminance' | 'temperature' | 'humidity' | 'carbon_dioxide' | 'volatile_organic_compounds_parts' | 'volatile_organic_compounds'

/** A selected reading or an aggregate in the room header. */
export interface GlanceItem {
  id: Gauge | 'lights' | 'covers' | 'media' | `fact-${string}`
  text: string
  /** `warm` is a light that is on. */
  tone: Tone | 'warm'
  /** The Connect card's bold heading for this reading. */
  group?: string
  /** The same heading where it starts `text`, on the first reading shown of a group. */
  head?: string
}

const GLANCE_TEXT = 32
const GLANCE_UNIT = 12
/** Media states that say outright the player is not playing. Any other state but playing is unknown. */
const NOT_PLAYING = new Set(['off', 'idle', 'paused', 'standby', 'on', 'buffering'])

/** Text on one line and no longer than the header can carry, ending in an ellipsis when cut. */
function brief(value: AttributeValue | undefined, max = GLANCE_TEXT): string {
  if (typeof value !== 'string') return ''
  const text = value.replace(/[\p{Cc}\s]+/gu, ' ').trim()
  const chars = Array.from(text)
  return chars.length > max ? `${chars.slice(0, max - 1).join('').trimEnd()}…` : text
}

type Span = readonly [unit: string, low: number, high: number]
const NO_SPAN: Span = ['', 0, Infinity]
/**
 * The sensor device classes the header sums up, in order, each with its word
 * and the units it is read in with the span a reading must fall in. A class
 * with no units listed is read in any unit, from zero up.
 */
const GAUGES: readonly (readonly [id: Gauge, word: string, spans?: readonly Span[]])[] = [
  ['illuminance', 'Illuminance'],
  ['temperature', 'Temp', [['°F', -76, 212], ['°C', -60, 100]]],
  ['humidity', 'Humidity', [['%', 0, 100]]],
  ['carbon_dioxide', 'CO₂', [['ppm', 0, 1_000_000]]],
  ['volatile_organic_compounds_parts', 'VOC', [['ppb', 0, 1_000_000_000], ['ppm', 0, 1_000_000]]],
  ['volatile_organic_compounds', 'VOC', [['µg/m³', 0, Infinity], ['mg/m³', 0, Infinity], ['ppb', 0, 1_000_000_000]]],
]

function unknownPart(count: number): string | false {
  return count > 0 && `${count} unknown`
}

function range(values: readonly number[]): string {
  const low = trim(Math.min(...values))
  const high = trim(Math.max(...values))
  return low === high ? low : `${low}–${high}`
}

function measurement(state: string | null, span?: Span): number | null {
  const value = numeric(state ?? undefined)
  return value !== null && span && (value < span[1] || value > span[2]) ? null : value
}

/** Use the bank's words for states. A named meter still needs a real reading.
 * A unitless reading keeps its number without guessing a scale from its label. */
function roomFact(entry: Entry): GlanceItem {
  const { kind, state, attributes, raw } = entry
  const reading = describe(entry, 0)
  let { value } = reading
  let tone: GlanceItem['tone'] = reading.tone
  if (tone !== 'na' && kind === 'sensor') {
    const gauge = GAUGES.find(([id]) => id === attributes.device_class)
    const unit = brief(attributes.unit_of_measurement)
    const span = gauge?.[2] ? gauge[2].find(([name]) => name === unit) : gauge && NO_SPAN
    const measured = measurement(state, span)
    if ((gauge || unit) && measured === null) {
      value = 'Unknown'
      tone = 'na'
    } else if (measured !== null && (unit === '°F' || unit === '%')) value = Math.round(measured) + unit
  }
  value = brief(value) || 'Unknown'
  const id = `fact-${entry.key}` as const
  const label = entry.glanceLabel ?? brief(entry.label, 26)
  // The card's own phrase, for example "Kitchen: Shade {}". The gateway has already put "Vacant" or
  // "Daylight" in place of {} where the card has a word for the state.
  const phrase = typeof raw?.glanceText === 'string' && /^([A-Z][a-z]+): ([A-Za-z0-9 {}]{2,40})$/.exec(raw.glanceText)
  if (!phrase) return { id, text: `${label} ${value}`, tone }
  const [, group, words] = phrase
  // A missing reading names what is missing. Its words around the value may not.
  if (tone === 'na') return { id, group, text: `${label} ${value}`, tone }
  // Colour marks what is lit, moving, playing, occupied or unlocked, not an open shade or a dark evening.
  const quiet = kind === 'sensor' || /(Dark|Connected)$/.test(words) || (kind === 'cover' && attributes.device_class !== 'garage' && state === 'open')
  return { id, group, text: words.replace('{}', value), tone: quiet ? 'idle' : kind === 'light' && tone === 'on' ? 'warm' : tone }
}

/** Keep whole facts in gateway order. The shell carries the stale warning. */
export function roomGlance(entries: readonly Entry[]): GlanceItem[] {
  const selected = entries.filter(e => e.glanceOrder && e.glanceLabel)
  if (selected.length) {
    selected.sort((a, b) => Number(a.glanceOrder) - Number(b.glanceOrder))
    let last: string | undefined
    return selected.slice(0, 12).map((entry) => {
      const item = roomFact(entry)
      if (!item.group || item.group === last || item.tone === 'na') return item
      const head = last = item.group
      return { ...item, head, text: `${head} ${item.text}` }
    })
  }

  // Keep the names of individual covers beside a lock or garage door, even
  // when a missing reading strips a cover's device class.
  const nameCovers = entries.some(e =>
    (e.kind === 'lock' && e.group === 'doors') || (e.kind === 'cover' && e.attributes.device_class === 'garage')
  )
  const items = entries.filter(e =>
    (e.kind === 'lock' && e.group === 'doors') ||
    (e.kind === 'binary_sensor' && accessState(e)) ||
    (e.kind === 'cover' && nameCovers)
  ).map(roomFact)
  const plural = (count: number, noun: string): string => (count === 1 ? noun : `${noun}s`)

  const lights = entries.filter((entry) => entry.kind === 'light')
  if (lights.length > 0) {
    const on = lights.filter((entry) => entry.state === 'on').length
    const unknown = lights.length - on - lights.filter((entry) => entry.state === 'off').length
    const noun = plural(lights.length, 'light')
    items.push({
      id: 'lights',
      text: unknown === lights.length ? `${unknown} ${noun} unknown` : [`${on} of ${lights.length} ${noun} on`, unknownPart(unknown)].filter(Boolean).join(', '),
      tone: on > 0 ? 'on' : unknown > 0 ? 'na' : 'idle',
    })
  }

  for (const [id, word, spans] of GAUGES) {
    const values: number[] = []
    const units = new Set<string>()
    let unknown = 0
    for (const { kind, state, attributes } of entries) {
      if (kind !== 'sensor' || attributes.device_class !== id) continue
      const unit = typeof attributes.unit_of_measurement === 'string' ? attributes.unit_of_measurement.trim() : ''
      const span = spans ? spans.find((known) => known[0] === unit) : NO_SPAN
      if (!span) continue
      const value = measurement(state, span)
      if (value === null) {
        unknown++
        continue
      }
      units.add(unit)
      values.push(value)
    }
    if (values.length + unknown === 0) continue
    // Readings in different units are counted, not put on one scale.
    const reading = values.length === 0 ? 'unknown' : units.size > 1 ? `${values.length} readings` : withUnit(range(values), brief([...units][0], GLANCE_UNIT))
    items.push({
      id,
      text: [`${word} ${reading}`, values.length > 0 && unknownPart(unknown)].filter(Boolean).join(', '),
      tone: values.length === 0 ? 'na' : 'idle',
    })
  }

  const covers = nameCovers ? [] : entries.filter((entry) => entry.kind === 'cover')
  if (covers.length > 0) {
    const open = covers.filter((entry) => entry.state === 'open')
    const moving = covers.filter((entry) => entry.state === 'opening' || entry.state === 'closing').length
    const unknown = covers.length - open.length - moving - covers.filter((entry) => entry.state === 'closed').length
    const noun = plural(covers.length, 'cover')
    // A position is given only when every open cover sent one between 0 and 100.
    const positions = open.map((entry) => numeric(entry.attributes.current_position)).filter((at): at is number => at !== null && at >= 0 && at <= 100)
    const at = open.length > 0 && positions.length === open.length ? ` at ${range(positions.map(Math.round))}%` : ''
    items.push({
      id: 'covers',
      text:
        unknown === covers.length
          ? `${unknown} ${noun} unknown`
          : [`${open.length} of ${covers.length} ${noun} open${at}`, moving > 0 && `${moving} moving`, unknownPart(unknown)].filter(Boolean).join(', '),
      tone: open.length + moving > 0 ? 'on' : unknown > 0 ? 'na' : 'idle',
    })
  }

  const players = entries.filter((entry) => entry.kind === 'media_player')
  const playing = players.filter((entry) => entry.state === 'playing')
  const silent = players.filter((entry) => entry.state !== null && NOT_PLAYING.has(entry.state)).length
  const unheard = players.length - playing.length - silent
  // A room where every player says it is not playing has no media part: the header makes no claim of silence.
  if (playing.length > 0 || unheard > 0) {
    const title = playing.length === 1 ? brief(playing[0].attributes.media_title) : ''
    const label = playing.length === 1 ? brief(playing[0].label) : ''
    const what =
      playing.length === 0
        ? null
        : playing.length > 1
          ? `${playing.length} playing`
          : title !== ''
            ? `Playing ${title}`
            : label !== ''
              ? `Playing on ${label}`
              : 'Playing'
    items.push({
      id: 'media',
      text: what === null ? `Media ${unheard} unknown` : [what, unknownPart(unheard)].filter(Boolean).join(', '),
      tone: playing.length > 0 ? 'on' : 'na',
    })
  }
  return compact(items)
}

function compact(items: GlanceItem[]): GlanceItem[] {
  let remaining = 180
  for (const [index, item] of items.entries()) {
    if (item.text.length > remaining) return items.slice(0, index)
    remaining -= item.text.length + 3
  }
  return items
}
