import type { StorageLike } from './layout.ts'

/** Display text belongs to the current model; only the stable opaque key is saved. */
export interface RoomOrderEntry {
  key: string
  label: string
}

export interface RoomSection<T extends RoomOrderEntry = RoomOrderEntry> {
  id: string
  label: string
  entries: readonly T[]
  /** Available entries omitted by the reference dashboard, offered in the editor. */
  hiddenByDefault?: readonly string[]
  /** Entries named in the room's header, which is chosen apart from their tile. */
  summaryKeys?: readonly string[]
}

export interface RoomPreference {
  v: 1
  room: string
  /** All currently available keys, including hidden entries, in section order. */
  order: string[]
  hidden: string[]
  /** Keys left out of the room's header on purpose. */
  muted?: string[]
}

const OPAQUE_KEY = /^[a-z][a-z0-9_]{0,39}$/
const ROOM_ID = /^(?:rooms\/)?[a-z][a-z0-9-]{0,63}$/
const DISPLAY_ID = /^[a-zA-Z0-9_-]{1,80}$/

/** Browser storage is display-local; the explicit scope also keeps rooms independent. */
export function roomOrderKey(displayId: string, room: string): string {
  if (!DISPLAY_ID.test(displayId) || !ROOM_ID.test(room)) throw new Error('Invalid room preference scope')
  return `panel.room-order.v1.${displayId}.${encodeURIComponent(room)}`
}

/** The sections with their entries in this order, and what it does not name after the rest. A duplicate or invalid key never gets here. */
function sorted<T extends RoomOrderEntry>(sections: readonly RoomSection<T>[], order: readonly unknown[]): RoomSection<T>[] {
  const seen = new Set<string>()
  const rank = ({ key }: RoomOrderEntry) => order.indexOf(key) + 1 || 1e9
  return sections
    .map(section => ({
      ...section,
      entries: section.entries.filter(({ key }) => OPAQUE_KEY.test(key) && !seen.has(key) && seen.add(key)).sort((a, b) => rank(a) - rank(b)),
    }))
    .filter(section => section.entries.length)
    .sort((a, b) => rank(a.entries[0]) - rank(b.entries[0]))
}

const list = (value: unknown): unknown[] => Array.isArray(value) ? value : []

/**
 * Keep the available saved keys once, append new entries within their reference
 * section, and apply reference visibility to newly available keys. A saved
 * visible choice can therefore reveal an entry hidden by the reference.
 * Headings follow their first saved entry; heading IDs and labels are never stored.
 */
export function resolveRoomPreference(room: string, sections: readonly RoomSection[], saved: unknown): RoomPreference {
  const given = saved as RoomPreference | null
  const valid = given?.v === 1 && given.room === room && Array.isArray(given.order) && Array.isArray(given.hidden) ? given : undefined
  const known = list(valid?.order), hidden = list(valid?.hidden), muted = list(valid?.muted)
  const available = sorted(sections, known)
  const keys = (wanted: (key: string, section: RoomSection) => unknown) =>
    available.flatMap(section => section.entries.map(({ key }) => key).filter(key => wanted(key, section)))
  const quiet = keys((key, { summaryKeys }) => summaryKeys?.includes(key) && muted.includes(key))
  return {
    v: 1, room, order: keys(() => true),
    hidden: keys((key, { hiddenByDefault }) => hidden.includes(key) || !known.includes(key) && hiddenByDefault?.includes(key)),
    ...(quiet.length && { muted: quiet }),
  }
}

/** The same sections and entries, reordered by opaque key, with hidden rows optionally included. */
export function roomSections<T extends RoomOrderEntry>(
  sections: readonly RoomSection<T>[], preference: RoomPreference, includeHidden = false,
): RoomSection<T>[] {
  const { order, hidden } = resolveRoomPreference(preference.room, sections, preference)
  return sorted(sections, order)
    .map(section => ({ ...section, entries: section.entries.filter(({ key }) => includeHidden || !hidden.includes(key)) }))
    .filter(section => section.entries.length)
}

/** Move one row within its heading, including hidden rows, without mutating inputs. */
export function moveRoomEntry(room: string, sections: readonly RoomSection[], preference: RoomPreference, key: string, delta: -1 | 1): RoomPreference {
  const clean = resolveRoomPreference(room, sections, preference)
  const { order } = clean
  const row = roomSections(sections, clean, true).map(section => section.entries.map(entry => entry.key)).find(keys => keys.includes(key))
  const other = row?.[row.indexOf(key) + delta]
  return other ? { ...clean, order: order.map(each => each === key ? other : each === other ? key : each) } : clean
}

/** Move a complete heading by moving its available entry keys as one block. */
export function moveRoomSection(room: string, sections: readonly RoomSection[], preference: RoomPreference, sectionId: string, delta: -1 | 1): RoomPreference {
  const clean = resolveRoomPreference(room, sections, preference)
  const ordered = roomSections(sections, clean, true)
  const from = ordered.findIndex(section => section.id === sectionId)
  if (from < 0 || !ordered[from + delta]) return clean
  ordered.splice(from + delta, 0, ...ordered.splice(from, 1))
  return { ...clean, order: ordered.flatMap(section => section.entries.map(entry => entry.key)) }
}

/** Summary visibility is independent of whether the source is also shown as a tile. What is not available is not kept. */
const toggle = (what: 'hidden' | 'muted') => (room: string, sections: readonly RoomSection[], preference: RoomPreference, key: string) => {
  const clean = resolveRoomPreference(room, sections, preference)
  const chosen = clean[what] ?? []
  return resolveRoomPreference(room, sections, { ...clean, [what]: chosen.includes(key) ? chosen.filter(each => each !== key) : [...chosen, key] })
}
export const toggleRoomEntry = toggle('hidden')
export const toggleRoomSummary = toggle('muted')

export function loadRoomPreference(
  storage: StorageLike | null,
  displayId: string,
  room: string,
  sections: readonly RoomSection[],
): RoomPreference {
  try {
    const text = storage?.getItem(roomOrderKey(displayId, room))
    return resolveRoomPreference(room, sections, text ? JSON.parse(text) : null)
  } catch {
    return resolveRoomPreference(room, sections, null)
  }
}

/** Reconcile once more at Save, so removed entries and extra object fields never persist. */
export function saveRoomPreference(
  storage: StorageLike | null,
  displayId: string,
  room: string,
  sections: readonly RoomSection[],
  preference: RoomPreference,
): boolean {
  try {
    if (!storage) return false
    storage.setItem(roomOrderKey(displayId, room), JSON.stringify(resolveRoomPreference(room, sections, preference)))
    return true
  } catch {
    return false
  }
}

/** Call only on Save; staging a reset in the editor leaves storage untouched. */
export function resetRoomPreference(
  storage: StorageLike | null,
  displayId: string,
  room: string,
  sections: readonly RoomSection[],
): { preference: RoomPreference; saved: boolean } {
  let saved = false
  try {
    if (storage) {
      storage.removeItem(roomOrderKey(displayId, room))
      saved = true
    }
  } catch {
    // The current display can still apply the reference without persistent storage.
  }
  return { preference: resolveRoomPreference(room, sections, null), saved }
}
