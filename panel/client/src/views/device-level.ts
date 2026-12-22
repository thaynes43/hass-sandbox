import { brightnessPercent, type Entry } from '../core/view-model.ts'

// Grouped shades may omit device_class. Never treat entry controls as shades.
export function isShade(entry: Entry): boolean {
  return entry.kind === 'cover' && entry.group === 'covers' &&
    !['garage', 'door', 'gate'].includes(String(entry.attributes.device_class))
}

/** Use the last reported position even in motion. Open alone does not mean 100%. */
export function tileLevel(entry: Entry): number | null {
  const { kind, state, attributes } = entry
  let raw
  if (isShade(entry)) {
    if (!['open', 'opening', 'closing', 'closed'].includes(state ?? '')) return null
    raw = attributes.current_position
  } else if (state === 'on' && kind === 'light') raw = attributes.brightness
  else if (state === 'on' && kind === 'fan') raw = attributes.percentage
  else return null

  if (typeof raw !== 'number' && !(typeof raw === 'string' && /^\d+(?:\.\d+)?$/.test(raw.trim()))) return null
  const n = Number(raw)
  if (!Number.isFinite(n) || n < 0 || n > (kind === 'light' ? 255 : 100)) return null
  if (state === 'closed' && n !== 0) return null
  return kind === 'light' ? brightnessPercent(n) : Math.round(n)
}
