import { describe, words, type Entry, type Tone } from './view-model.ts'

/** A thermostat as Home says it. The gateway sends it with every word (`climate_reading`), and it never carries a control grant. */
export interface Glance {
  label: string
  /** The mode in words. */
  mode: string
  tone: Tone
  /** The number alone, or null when it was not reported. */
  current: string | null
  /** With its unit: one target, or a range such as 68–72°. */
  target: string | null
  unit: string
  /** `heating` or `cooling` while it does that, or an empty text. */
  active: string
  /** The mode in words, or what it is doing about the temperature now. */
  doing: string
}

/** A gateway from before these words, as after a rollback, sends only the readings. They are said as they came. */
export function climateGlance(entry: Entry): Glance {
  if (entry.details?.glance) return entry.details.glance
  const { tone } = describe(entry, 0)
  const mode = words(entry.state ?? 'unavailable')
  const { current_temperature: now, temperature: one, target_temp_low: low, target_temp_high: high } = entry.attributes
  const target = one ?? (low && high && `${low}–${high}`)
  return { label: entry.label, mode, tone, current: now ? `${now}` : null, target: target ? target + '°' : null, unit: '°', active: '', doing: mode }
}
