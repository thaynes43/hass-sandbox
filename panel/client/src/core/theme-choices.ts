import type { StorageLike } from './layout.ts'
import { resolveTheme, STORAGE_FORMAT, THEME_KEY, type ThemeChoice } from './theme.ts'

/** What the picker offers and how it keeps a choice. Startup needs only `theme.ts`. */
export const PALETTES = [
  { id: 'noctis', label: 'Noctis', note: 'Navy blue' },
  { id: 'ha', label: 'Home Assistant', note: 'Cyan and amber' },
  { id: 'graphite', label: 'Graphite', note: 'Charcoal gray' },
  { id: 'everyday', label: 'Everyday', note: 'Soft green' },
  { id: 'glass', label: 'Liquid Glass', note: 'Midnight blue' },
  { id: 'christmas', label: 'Christmas', note: 'Pine and gold' },
  { id: 'princess', label: 'Princess', note: 'Rose and gold' },
] as const

export const MODES = [
  { id: 'auto', label: 'Auto', note: 'Follows this device', icon: 'auto' },
  { id: 'light', label: 'Light', note: 'Always light', icon: 'weather' },
  { id: 'dark', label: 'Dark', note: 'Always dark', icon: 'moon' },
] as const

/** Writes the validated palette and mode and nothing else. False when the browser did not keep it. */
export function saveTheme(storage: StorageLike | null, choice: ThemeChoice): boolean {
  try {
    if (!storage) return false
    const { palette, mode } = resolveTheme(choice)
    storage.setItem(THEME_KEY, JSON.stringify({ v: STORAGE_FORMAT, palette, mode }))
    return true
  } catch {
    return false
  }
}

/** The choice in words, for the picker's header and Diagnostics. */
export function themeLabel(choice: ThemeChoice): string {
  const palette = PALETTES.find((candidate) => candidate.id === choice.palette)
  const mode = MODES.find((candidate) => candidate.id === choice.mode)
  return `${palette?.label ?? choice.palette}, ${mode?.label ?? choice.mode}`
}
