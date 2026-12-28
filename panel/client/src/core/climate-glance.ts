import type { Tone } from './view-model.ts'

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
