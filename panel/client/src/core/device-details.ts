import type { DeviceControls, Level } from './device-controls.ts'
import type { Handle } from './device-grants.ts'
import type { DeviceDetails, Entry } from './view-model.ts'

export type Press = Omit<Handle, 'submit'> & { invoke(): void }

/** Hue in 5 degree steps and saturation in percent, as the gateway takes them. */
export type Shade = { hue: number; saturation: number }
/** The original's four color favorites: its other four are whites, which the warmth slider covers. */
export const FAVORITES: readonly (Shade & { name: string })[] = [
  { name: 'Sky', hue: 44, saturation: 60 }, { name: 'Lilac', hue: 55, saturation: 40 },
  { name: 'Pink', hue: 61, saturation: 40 }, { name: 'Coral', hue: 2, saturation: 60 },
]
export const kelvin = (step: number) => 2000 + step * 50

/** A place on the color wheel as one number: the hue, in steps of 5 degrees, times this, plus the strength. */
export const WHEEL = 101
export const shadeOf = (at: number): Shade => ({ hue: Math.max(0, Math.floor(at / WHEEL)), saturation: Math.max(0, at % WHEEL) })

/** The light's own color, for its slider. */
const tintOf = ({ hue, saturation = 0 }: Partial<Shade> = {}) =>
  hue === undefined ? null : `hsl(${hue} ${Math.max(35, saturation)}% 62%)`

/** The readings among them, for the viewer build. It has no controls and leaves the rest out. */
export function deviceReadings({ details: { color, muted, plain } = {} }: Entry) {
  return { plain, tint: tintOf(color), muted }
}

/** A light that does not answer keeps its color and warmth controls, grey, so that nothing moves in its sheet. */
const last = new Map<string, DeviceDetails>()

/**
 * The controls a device reports beyond its tile. The gateway sends `details` only for what the
 * device supports, and a grant only for a control display. Without both there is no control.
 */
export function deviceDetails(controls: DeviceControls | undefined, entry: Entry) {
  const found = entry.details ?? {}
  const available = entry.state !== null && entry.state !== 'unavailable'
  if (available) last.set(entry.key, found)
  const { warmth: range, color, plain } = last.get(entry.key) ?? {}
  const handle = (op: string, reported: unknown, valid = true): Handle | undefined =>
    reported === undefined ? undefined : controls?.handle(entry, op, available && valid)
  // -1 stands for a reading the device does not give, so any choice is a change. So is any
  // place for a shade on its way, even the one it is passing: it is to stay there.
  const level = (a: Handle | undefined, value: number, args: (value: number) => Record<string, number>, passing = false): Level | undefined =>
    a && { enabled: a.enabled, pending: a.pending, note: a.note, value, passing, invoke: next => { if (next !== value || passing) a.submit(args(next)) } }
  const press = (a: Handle | undefined, args = {}): Press | undefined =>
    a && { enabled: a.enabled, pending: a.pending, note: a.note, invoke: () => a.submit(args) }
  const moving = /^(open|clos)ing$/.test(entry.state ?? '')
  // Most shades tilt only with the cloth down, and a tilt sent to an open one runs it all the way
  // down. A shade on its way up still reports the tilt it had. The gateway has the same rule.
  const tilts = found.position === 0 || (found.tilt! > 0 && !moving)
  const percent = (op: 'position' | 'tilt', valid = true) => {
    const value = found[op]
    return value === undefined ? undefined : level(handle(op, value, valid), value, percent => ({ percent }), op === 'position' && moving)
  }

  const warm = range && level(handle('warmth', range), range.value ? Math.round((range.value - 2000) / 50) : -1, step => ({ step }))
  const warmth = warm && { ...warm, min: Math.ceil((range.min - 2000) / 50), max: Math.floor((range.max - 2000) / 50) }
  const paint = handle('color', color)

  return {
    /** A light that is on or off, and has no brightness to show. */
    plain,
    warmth,
    color: level(paint, color?.hue === undefined ? -1 : Math.round(color.hue / 5) % 72 * WHEEL + color.saturation!, shadeOf),
    favorite: ({ hue, saturation }: Shade) => press(paint, { hue, saturation }),
    tint: available ? tintOf(color) : null,
    position: percent('position'),
    tilt: percent('tilt', tilts),
    tilts,
    muted: found.muted,
  }
}
