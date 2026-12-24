import { levelOf, type Entry } from '../core/view-model.ts'

// Grouped shades may omit device_class. Never treat entry controls as shades.
export function isShade(entry: Entry): boolean {
  return entry.kind === 'cover' && entry.group === 'covers' &&
    !['garage', 'door', 'gate'].includes(String(entry.attributes.device_class))
}

/** Use the last reported position even in motion. Open alone does not mean 100%. */
export function tileLevel(entry: Entry): number | null {
  const { kind, state } = entry
  const level = levelOf(entry)
  if (isShade(entry) ? !/^(open|opening|closing|closed)$/.test(state ?? '') || state === 'closed' && level
    : state !== 'on' || kind !== 'light' && kind !== 'fan') return null
  return level
}
