import { numeric, temperatureUnit, trim, words, type AttributeValue, type Entry } from './view-model.ts'

// Match the shared one-decimal measurement precision without parsing display text.
function measurement(value: AttributeValue | undefined): string | null {
  const number = numeric(value)
  return number === null ? null : trim(number)
}

/** Home reads the thermostat's own measurements. It never reads or submits a control grant. */
export function climateGlance(entry: Entry) {
  const state = entry.state ?? 'unavailable'
  const mode = state.replace(/_/g, ' ').trim()
  const live = !!mode && state !== 'unknown' && state !== 'unavailable'
  const a = entry.attributes
  const unit = temperatureUnit(a) ?? '°'
  const single = measurement(a.temperature)
  const low = numeric(a.target_temp_low)
  const high = numeric(a.target_temp_high)
  const range = (state === 'auto' || state === 'heat_cool') && low !== null && high !== null && low >= -76 && low <= high && high <= 212
    ? `${measurement(low)}–${measurement(high)}` : null
  const target = single ?? range
  // Heating or cooling right now, unless the mode rules it out.
  const active = (state === 'heat' || range) && a.hvac_action === 'heating' || (state === 'cool' || range) && a.hvac_action === 'cooling'
    ? String(a.hvac_action) : ''
  return {
    label: entry.label.replace(/\s+Ecobee$/i, '') || entry.label,
    mode: mode ? words(mode) : 'Not reported',
    tone: live ? state === 'off' ? 'idle' : 'on' : 'na',
    current: live ? measurement(a.current_temperature) : null,
    target: live && target !== null ? target + unit : null,
    unit,
    active,
    /** The mode in words, or what it is doing about the temperature now. */
    doing: words(active || state) || 'Not reported',
  }
}
