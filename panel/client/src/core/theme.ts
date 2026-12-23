/**
 * The display pairs a palette with a light, dark or system-following mode.
 * The stylesheets define one block of color roles per palette. This file
 * names and validates the choices and keeps this browser's preference
 * separate from its layout order.
 */
import type { StorageLike } from './layout.ts'

// Only these IDs are needed to restore a saved choice at startup. `theme-choices.ts` names them.
const colors = ['noctis', 'ha', 'graphite', 'everyday', 'glass', 'christmas', 'princess'] as const
const modes = ['auto', 'light', 'dark'] as const
export type PaletteId = (typeof colors)[number]
export type ModeId = (typeof modes)[number]

/**
 * The palettes from Liquid Glass on dress the page beyond their colors. Their dress
 * travels with the theme picker, so App.svelte loads the picker's file at startup
 * when one of them is saved. Their colors are in app.css, like every palette's.
 */
export const dressed = (palette: PaletteId): boolean => colors.indexOf(palette) > 3

export interface ThemeChoice {
  palette: PaletteId
  mode: ModeId
}

/** Noctis Dark, whatever the device prefers (Q-01, 2026-12-14). */
export const DEFAULT_THEME: Readonly<ThemeChoice> = { palette: 'noctis', mode: 'dark' }

/** One key per browser. It shares nothing with the layout keys, so a layout reset leaves it alone. */
export const THEME_KEY = 'panel.theme'

export const STORAGE_FORMAT = 1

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
