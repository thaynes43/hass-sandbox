// Finds every fixed color in the client's source, so that a color which ought to follow the theme cannot
// slip in unnoticed. theme-colors.test.ts holds the short list of colors that must not follow it, and why.
import { readdirSync, readFileSync } from 'node:fs'
import { join, relative } from 'node:path'
import postcss from 'postcss'

const src = join(import.meta.dirname, '..', 'src')

/** A color written as itself: hex, a color function, or a named color. */
const COLOR = /#[0-9a-f]{3,8}\b|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\(|\b(?:white|black|red|green|blue|gray|grey|orange|yellow|purple|pink|gold|silver|navy|teal|maroon|olive|lime|aqua|fuchsia|crimson|tomato)\b/gi

/** Black or white mixed into a theme color only darkens or lightens it, which keeps it in the theme. */
const SHADE = /color-mix\(in \w+,\s*var\(--[\w-]+\)(?:\s+\d+%)?,\s*(?:#000|#000000|#fff|#ffffff|black|white)(?:\s+\d+%)?\)/gi

export type Literal = { file: string; where: string; value: string }

/** Rules whose every selector is inside one palette belong to that palette, wherever they are written. */
const inPalette = (selectors: string[]) => selectors.every((selector) => /data-palette=/.test(selector))

export function scanCss(file: string, css: string, out: Literal[]): void {
  const sheet = postcss.parse(css)
  sheet.walkDecls((declaration) => {
    const parent = declaration.parent
    const selectors = parent?.type === 'rule' ? (parent as postcss.Rule).selectors : []
    // The palettes' blocks in app.css are where the colors live.
    if (file === 'styles/app.css' && declaration.prop.startsWith('--') && (selectors.includes(':root') || inPalette(selectors))) return
    if (inPalette(selectors)) return
    const value = declaration.value.replace(SHADE, '')
    for (const [match] of value.matchAll(COLOR)) {
      const where = parent?.type === 'rule' ? (parent as postcss.Rule).selector : parent?.type === 'atrule' ? `@${(parent as postcss.AtRule).name}` : '?'
      out.push({ file, where: `${where.replace(/\s+/g, ' ')} { ${declaration.prop} }`, value: match.toLowerCase() })
    }
  })
}

export function scanScript(file: string, code: string, out: Literal[]): void {
  // A color in code is a quoted string that is a color or holds one.
  for (const [quoted] of code.matchAll(/'[^'\n]*'|"[^"\n]*"|`[^`]*`/g)) {
    const body = quoted.slice(1, -1).replace(SHADE, '')
    if (!/^#[0-9a-f]{3,8}$/i.test(body) && !/(?:light-dark|rgba?|hsla?|color-mix)\(|#[0-9a-f]{3,8}\b(?=[\s,);]|$)/i.test(body)) continue
    for (const [match] of body.matchAll(COLOR)) out.push({ file, where: quoted.slice(0, 60), value: match.toLowerCase() })
  }
}

function walk(directory: string): string[] {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const path = join(directory, entry.name)
    return entry.isDirectory() ? walk(path) : [path]
  })
}

/** Every fixed color in src, outside the palettes' own blocks and rules. */
export function literals(): Literal[] {
  const out: Literal[] = []
  for (const path of walk(src)) {
    const file = relative(src, path)
    const text = readFileSync(path, 'utf8')
    if (file.endsWith('.css')) scanCss(file, text, out)
    else if (file.endsWith('.svelte')) {
      for (const [, css] of text.matchAll(/<style[^>]*>([\s\S]*?)<\/style>/g)) scanCss(file, css, out)
      for (const [, code] of text.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)) scanScript(file, code, out)
      const markup = text.replace(/<style[^>]*>[\s\S]*?<\/style>|<script[^>]*>[\s\S]*?<\/script>/g, '')
      for (const [attribute] of markup.matchAll(/\bstyle(?::[\w-]+)?=(?:"[^"]*"|\{[^}]*\})/g)) scanScript(file, `'${attribute.replace(/'/g, '"')}'`, out)
    } else if (/\.(ts|js)$/.test(file)) scanScript(file, text, out)
  }
  return out
}
