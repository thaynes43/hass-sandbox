import { calendarClockText } from './sheet-words.ts'
import { brightnessText, clockText, degrees, percent, temperatureUnit, trim, words, type AttributeName, type Entry } from './view-model.ts'

const ATTRIBUTE_LABELS: Readonly<Record<AttributeName, string>> = {
  unit_of_measurement: 'Unit',
  temperature: 'Temperature',
  current_temperature: 'Current temperature',
  target_temp_low: 'Heat target',
  target_temp_high: 'Cool target',
  current_humidity: 'Current humidity',
  humidity: 'Humidity',
  brightness: 'Brightness',
  percentage: 'Speed',
  percentage_step: 'Speed step',
  current_position: 'Position',
  media_title: 'Title',
  media_artist: 'Artist',
  volume_level: 'Volume',
  message: 'Message',
  start_time: 'Starts',
  end_time: 'Ends',
  remaining: 'Remaining',
  finishes_at: 'Finishes',
  last_changed: 'Last changed',
  duration: 'Duration',
  device_class: 'Type',
  hvac_action: 'Activity',
}
const labels: Readonly<Record<string, string>> = ATTRIBUTE_LABELS

/** Every attribute the gateway sent for the entry, named and formatted for reading. */
export function attributeRows(entry: Entry, now: number): [name: string, value: string][] {
  const rows: [string, string][] = []
  for (const [name, value] of Object.entries(entry.attributes)) {
    if (entry.kind === 'weather') {
      if (name === 'temperature_unit' || name === 'unit_of_measurement') continue
      if (name === 'temperature') {
        const temperature = degrees(value, temperatureUnit(entry.attributes) ?? '°')
        if (temperature !== null) rows.push([labels[name], temperature])
        continue
      }
    }
    let text: string | null
    if (typeof value === 'boolean') text = value ? 'Yes' : 'No'
    else if (name === 'brightness') text = brightnessText(value)
    else if (name === 'volume_level') text = percent(value, 100)
    else if (name === 'percentage' || name === 'current_position' || name.endsWith('humidity')) text = percent(value)
    else if (name.endsWith('temperature') || name === 'target_temp_low' || name === 'target_temp_high') text = degrees(value)
    else if (name === 'start_time' || name === 'end_time') {
      text = entry.kind === 'calendar' ? calendarClockText(value, now) : clockText(value, now)
    } else if (name === 'finishes_at' || name === 'last_changed' || name.endsWith(' fetch')) text = clockText(value, now)
    else if (name === 'device_class' || name === 'hvac_action') text = words(String(value))
    else text = typeof value === 'number' ? trim(value) : value
    rows.push([labels[name] ?? words(name), text ?? String(value)])
  }
  return rows
}
