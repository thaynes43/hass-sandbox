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
  /** Summary-only sources whose header visibility can be chosen independently. */
  summaryKeys?: readonly string[]
}

export interface RoomPreference {
  v: 1
  room: string
  /** All currently available keys, including hidden entries, in section order. */
  order: string[]
  hidden: string[]
  /** Eligible summary-only keys explicitly hidden in the room header. */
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

/** Remove duplicate and invalid keys before they can reach a preference or editor. */
function eligibleSections<T extends RoomOrderEntry>(sections: readonly RoomSection<T>[]): RoomSection<T>[] {
  const seen = new Set<string>()
  return sections.map(section => ({
    ...section,
    entries: section.entries.filter(entry => {
      if (!OPAQUE_KEY.test(entry.key) || seen.has(entry.key)) return false
      seen.add(entry.key)
      return true
    }),
  })).filter(section => section.entries.length > 0)
}

function savedPreference(room: string, saved: unknown): saved is RoomPreference {
  return typeof saved === 'object' && saved !== null && !Array.isArray(saved)
    && 'v' in saved && saved.v === 1 && 'room' in saved && saved.room === room
    && 'order' in saved && Array.isArray(saved.order) && 'hidden' in saved && Array.isArray(saved.hidden)
}

/**
 * Keep the available saved keys once, append new entries within their reference
 * section, and apply reference visibility to newly available keys. A saved
 * visible choice can therefore reveal an entry hidden by the reference.
 * Headings follow their first saved entry; heading IDs and labels are never stored.
 */
export function resolveRoomPreference(
  room: string,
  sections: readonly RoomSection[],
  saved: unknown,
): RoomPreference {
  const available = eligibleSections(sections)
  const valid = savedPreference(room, saved) ? saved : null
  const known = new Set(valid?.order.filter(key => typeof key === 'string' && OPAQUE_KEY.test(key)) ?? [])
  const hidden = new Set(valid?.hidden.filter(key => typeof key === 'string' && OPAQUE_KEY.test(key)) ?? [])
  const entrySections = new Map(available.flatMap((section, index) => section.entries.map(entry => [entry.key, index] as const)))
  const sectionOrder: number[] = []
  const ordered = available.map(() => [] as string[])
  const seen = new Set<string>()
  for (const key of valid?.order ?? []) {
    if (typeof key !== 'string' || seen.has(key)) continue
    const section = entrySections.get(key)
    if (section === undefined) continue
    seen.add(key)
    if (!sectionOrder.includes(section)) sectionOrder.push(section)
    ordered[section].push(key)
  }
  available.forEach((section, index) => {
    if (!sectionOrder.includes(index)) sectionOrder.push(index)
    const defaults = new Set(section.hiddenByDefault ?? [])
    for (const entry of section.entries) {
      if (!seen.has(entry.key)) ordered[index].push(entry.key)
      if (!known.has(entry.key) && defaults.has(entry.key)) hidden.add(entry.key)
    }
  })
  const order = sectionOrder.flatMap(index => ordered[index])
  const summaryKeys = new Set(available.flatMap(section => section.entries
    .filter(entry => section.summaryKeys?.includes(entry.key)).map(entry => entry.key)))
  const savedMuted = new Set(Array.isArray(valid?.muted) ? valid.muted : [])
  const muted = order.filter(key => summaryKeys.has(key) && savedMuted.has(key))
  return { v: 1, room, order, hidden: order.filter(key => hidden.has(key)), ...(muted.length ? { muted } : {}) }
}

/** The same sections and entries, reordered by opaque key, with hidden rows optionally included. */
export function roomSections<T extends RoomOrderEntry>(
  sections: readonly RoomSection<T>[],
  preference: RoomPreference,
  includeHidden = false,
): RoomSection<T>[] {
  const clean = resolveRoomPreference(preference.room, sections, preference)
  const rank = new Map(clean.order.map((key, index) => [key, index]))
  const hidden = new Set(includeHidden ? [] : clean.hidden)
  return eligibleSections(sections)
    .map(section => ({
      ...section,
      entries: [...section.entries].sort((a, b) => rank.get(a.key)! - rank.get(b.key)!),
    }))
    .sort((a, b) => rank.get(a.entries[0].key)! - rank.get(b.entries[0].key)!)
    .map(section => ({ ...section, entries: section.entries.filter(entry => !hidden.has(entry.key)) }))
    .filter(section => section.entries.length > 0)
}

/** Move one row within its heading, including hidden rows, without mutating inputs. */
export function moveRoomEntry(
  room: string,
  sections: readonly RoomSection[],
  preference: RoomPreference,
  key: string,
  delta: -1 | 1,
): RoomPreference {
  const clean = resolveRoomPreference(room, sections, preference)
  const section = roomSections(sections, clean, true).find(section => section.entries.some(entry => entry.key === key))
  if (!section) return clean
  const from = section.entries.findIndex(entry => entry.key === key)
  const target = section.entries[from + delta]
  if (!target) return clean
  const a = clean.order.indexOf(key)
  const b = clean.order.indexOf(target.key)
  ;[clean.order[a], clean.order[b]] = [clean.order[b], clean.order[a]]
  return clean
}

/** Move a complete heading by moving its available entry keys as one block. */
export function moveRoomSection(
  room: string,
  sections: readonly RoomSection[],
  preference: RoomPreference,
  sectionId: string,
  delta: -1 | 1,
): RoomPreference {
  const clean = resolveRoomPreference(room, sections, preference)
  const ordered = roomSections(sections, clean, true)
  const from = ordered.findIndex(section => section.id === sectionId)
  const to = from + delta
  if (from < 0 || to < 0 || to >= ordered.length) return clean
  const [section] = ordered.splice(from, 1)
  ordered.splice(to, 0, section)
  return { ...clean, order: ordered.flatMap(section => section.entries.map(entry => entry.key)) }
}

export function toggleRoomEntry(
  room: string,
  sections: readonly RoomSection[],
  preference: RoomPreference,
  key: string,
): RoomPreference {
  const clean = resolveRoomPreference(room, sections, preference)
  if (!clean.order.includes(key)) return clean
  const hidden = new Set(clean.hidden)
  if (hidden.has(key)) hidden.delete(key)
  else hidden.add(key)
  return { ...clean, hidden: clean.order.filter(key => hidden.has(key)) }
}

/** Summary visibility is independent of whether the source is also shown as a tile. */
export function toggleRoomSummary(
  room: string,
  sections: readonly RoomSection[],
  preference: RoomPreference,
  key: string,
): RoomPreference {
  const clean = resolveRoomPreference(room, sections, preference)
  const eligible = eligibleSections(sections).some(section => section.summaryKeys?.includes(key)
    && section.entries.some(entry => entry.key === key))
  if (!eligible) return clean
  const muted = new Set(clean.muted ?? [])
  if (muted.has(key)) muted.delete(key)
  else muted.add(key)
  return resolveRoomPreference(room, sections, { ...clean, muted: [...muted] })
}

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
