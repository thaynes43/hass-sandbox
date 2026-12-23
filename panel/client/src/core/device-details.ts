import type { DeviceControls, Level } from './device-controls.ts'
import type { Handle } from './device-grants.ts'
import { isModel } from './protocol.ts'
import type { Entry } from './view-model.ts'

export type Press = Omit<Handle, 'submit'> & { invoke(): void }

/** Hue in 5 degree steps and saturation in percent, as the gateway takes them. */
export interface Shade { hue: number; saturation: number }
/** The original's four color favorites: its other four are whites, which the warmth slider covers. */
export const FAVORITES: readonly (Shade & { name: string })[] = [
  { name: 'Sky', hue: 44, saturation: 60 }, { name: 'Lilac', hue: 55, saturation: 40 },
  { name: 'Pink', hue: 61, saturation: 40 }, { name: 'Coral', hue: 2, saturation: 60 },
]
export const kelvin = (step: number) => 2000 + step * 50

function whole(value: unknown, low: number, high: number): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= low && value <= high ? value : null
}

/** The light's own color, for its slider. */
const tintOf = (hue: number | null, saturation: number | null) =>
  hue === null ? null : `hsl(${hue} ${Math.max(35, saturation ?? 0)}% 62%)`

/** The readings among them, for the viewer build. It has no controls and leaves the rest out. */
export function deviceReadings({ raw }: Entry) {
  const { color, muted } = isModel(raw?.details) ? raw.details : {} as Record<string, unknown>
  return {
    tint: isModel(color) ? tintOf(whole(color.hue, 0, 360), whole(color.saturation, 0, 100)) : null,
    muted: typeof muted === 'boolean' ? muted : undefined,
  }
}

/**
 * The controls a device reports beyond its tile. The gateway sends `details` only for what the
 * device supports, and a grant only for a control display. Without both there is no control.
 */
export function deviceDetails(controls: DeviceControls | undefined, entry: Entry) {
  const found = isModel(entry.raw?.details) ? entry.raw.details : {}
  const available = entry.state !== null && entry.state !== 'unavailable'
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
  const tilts = found.position === 0 || (Number(found.tilt) > 0 && !moving)
  const percent = (op: 'position' | 'tilt', valid = true) => {
    const value = whole(found[op], 0, 100)
    return value === null ? undefined : level(handle(op, value, valid), value, percent => ({ percent }), op === 'position' && moving)
  }

  const range = isModel(found.warmth) ? found.warmth : {}
  const min = whole(range.min, 2000, 7000)
  const max = whole(range.max, 2000, 7000)
  const shown = whole(range.value, 1000, 20000)
  const warm = min === null || max === null || min >= max ? undefined
    : level(handle('warmth', range), shown === null ? -1 : Math.round((shown - 2000) / 50), step => ({ step }))
  const warmth = warm && { ...warm, min: Math.ceil((Number(min) - 2000) / 50), max: Math.floor((Number(max) - 2000) / 50) }

  const color = isModel(found.color) ? found.color : undefined
  const hue = whole(color?.hue, 0, 360)
  const saturation = whole(color?.saturation, 0, 100)
  const paint = handle('color', color)
  // A new hue keeps how vivid the light is now. A white light starts vivid.
  const depth = saturation === null ? 100 : Math.max(20, Math.min(100, Math.round(saturation / 20) * 20))
  const spin = hue === null ? -1 : Math.round(hue / 5) % 72

  const muted = typeof found.muted === 'boolean' ? found.muted : undefined
  const track = entry.state === 'playing' || entry.state === 'paused'
  return {
    warmth,
    hue: level(paint, spin, hue => ({ hue, saturation: depth })),
    vivid: hue === null ? undefined : level(paint, depth / 20, step => ({ hue: spin, saturation: step * 20 })),
    favorite: ({ hue, saturation }: Shade) => press(paint, { hue, saturation }),
    tint: tintOf(hue, saturation),
    position: percent('position'),
    tilt: percent('tilt', tilts),
    tilts,
    next: press(handle('next', found.next, track)),
    previous: press(handle('previous', found.previous, track)),
    mute: press(handle('mute', muted), { on: !muted }),
    toggle: entry.state === 'on' ? press(handle('toggle', found.toggle)) : undefined,
    off: press(handle('off', found.off, entry.state !== 'off' && entry.state !== 'standby')),
    muted,
  }
}
