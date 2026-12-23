/**
 * The display pairs a palette with a light, dark or system-following mode.
 * The stylesheets define one block of color roles per palette. This file
 * names and validates the choices and keeps this browser's preference
 * separate from its layout order.
 */
import type { StorageLike } from './layout.ts'

export const PALETTES = [
  { id: 'noctis', label: 'Noctis', note: 'Navy blue' },
  { id: 'ha', label: 'Home Assistant', note: 'Cyan and amber' },
  { id: 'graphite', label: 'Graphite', note: 'Charcoal gray' },
  { id: 'everyday', label: 'Everyday', note: 'Soft green' },
  { id: 'glass', label: 'Liquid Glass', note: 'Midnight blue' },
  { id: 'christmas', label: 'Christmas', note: 'Pine and gold' },
] as const

export const MODES = [
  { id: 'auto', label: 'Auto', note: 'Follows this device', icon: 'auto' },
  { id: 'light', label: 'Light', note: 'Always light', icon: 'weather' },
  { id: 'dark', label: 'Dark', note: 'Always dark', icon: 'moon' },
] as const

// Only these IDs are needed to restore a saved choice at startup.
const colors = ['noctis', 'ha', 'graphite', 'everyday', 'glass', 'christmas'] as const
const modes = ['auto', 'light', 'dark'] as const
export type PaletteId = (typeof colors)[number]
export type ModeId = (typeof modes)[number]

export interface ThemeChoice {
  palette: PaletteId
  mode: ModeId
}

/** Noctis Dark, whatever the device prefers (Q-01, 2026-12-14). */
export const DEFAULT_THEME: Readonly<ThemeChoice> = { palette: 'noctis', mode: 'dark' }

/** One key per browser. It shares nothing with the layout keys, so a layout reset leaves it alone. */
export const THEME_KEY = 'panel.theme'

const STORAGE_FORMAT = 1

function field(saved: unknown, name: keyof ThemeChoice): unknown {
  return typeof saved === 'object' && saved !== null && !Array.isArray(saved) && name in saved
    ? (saved as Record<string, unknown>)[name]
    : undefined
}

/** Keeps a known palette and a known mode. Anything else becomes the default, each field on its own. */
export function resolveTheme(saved: unknown): ThemeChoice {
  const palette = field(saved, 'palette')
  const mode = field(saved, 'mode')
  return {
    palette: colors.find(id => id === palette) ?? DEFAULT_THEME.palette,
    mode: modes.find(id => id === mode) ?? DEFAULT_THEME.mode,
  }
}

/** Missing, unreadable, blocked or wrongly shaped storage loads the default. */
export function loadTheme(storage: StorageLike | null): ThemeChoice {
  try {
    const text = storage?.getItem(THEME_KEY)
    const parsed: unknown = text ? JSON.parse(text) : null
    if (typeof parsed === 'object' && parsed !== null && 'v' in parsed && parsed.v === STORAGE_FORMAT) {
      return resolveTheme(parsed)
    }
  } catch {
    // Fall through to the default.
  }
  return { ...DEFAULT_THEME }
}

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

/**
 * Puts the choice on the document root. The stylesheet does the rest: the
 * palette attribute selects a token block and the mode attribute a color
 * scheme, so Auto follows the system setting with no listener here.
 */
export function applyTheme(root: { setAttribute(name: string, value: string): void }, choice: ThemeChoice): void {
  const { palette, mode } = resolveTheme(choice)
  root.setAttribute('data-palette', palette)
  root.setAttribute('data-mode', mode)
}

/** The choice in words, for the picker's header and Diagnostics. */
export function themeLabel(choice: ThemeChoice): string {
  const palette = PALETTES.find((candidate) => candidate.id === choice.palette)
  const mode = MODES.find((candidate) => candidate.id === choice.mode)
  return `${palette?.label ?? choice.palette}, ${mode?.label ?? choice.mode}`
}
