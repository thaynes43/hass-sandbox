import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { Plugin } from 'vite'

/**
 * Short names for the panel's own CSS properties (`--surface`, `--device-accent`). The sources keep
 * the words, and the build writes one or two letters for each, the same in styles and in scripts.
 * They stand in about 1,600 places, so this saves about 800 gzip bytes, 330 of them in Home's styles.
 *
 * A name may stand in a stylesheet, in the `<style>` of a component, in a `style:--name` directive
 * and in a script as a quoted word of its own or in `var()`. It may not be put together from parts:
 * the build stops when a word is left anywhere in what it writes, the page included, or when
 * something asks for a property that nothing sets.
 *
 * `node css-names.ts` prints the short name of each word, to read a built file.
 */

/** Words that somebody outside the client uses. They stay words. A test looks for the uses. */
export const KEPT = [
  // The gateway sends the colors of the bars in a history.
  'cool', 'high', 'ink', 'muted', 'primary', 'surface', 'warm',
  // The browser tests read or set these on the page.
  'far', 'snap-step', 'span',
]

const STYLE = /(?<=<style[^>]*>)[\s\S]*?(?=<\/style>)/g
const IN_STYLE = /(?<![\w-])--([a-z](?:[\w-]*\w)?)/g
const IN_SCRIPT = /(?<=style:|var\(|(['"`]))--([a-z](?:[\w-]*\w)?)(?=\1|[=\s>/|),])/g

/** Calls `rename` for each name in a source file, and writes what it gives back. */
function eachName(file: string, code: string, rename: (name: string) => string): string {
  const inStyle = (css: string) => css.replace(IN_STYLE, (_, name: string) => `--${rename(name)}`)
  if (file.endsWith('.css')) return inStyle(code)
  return code.replace(IN_SCRIPT, (_, _quote, name: string) => `--${rename(name)}`).replace(STYLE, inStyle)
}

/**
 * One or two letters for each name, one for those that stand most often. None of them is a word that the
 * sources use too (`--y`, `--px`), so a text that is read twice comes out as it does the first time.
 */
export function shortNames(sources: Map<string, string>): Map<string, string> {
  const count = new Map<string, number>()
  for (const [file, code] of sources) {
    eachName(file, code, (name) => {
      count.set(name, (count.get(name) ?? 0) + 1)
      return name
    })
  }
  const letters = 'abcdefghijklmnopqrstuvwxyz'.split('')
  const free = [...letters, ...letters.flatMap((first) => letters.map((second) => first + second))].filter((name) => !count.has(name))
  return new Map([...count].filter(([name]) => !KEPT.includes(name))
    .sort(([a, m], [b, n]) => n - m || (a < b ? -1 : 1))
    .map(([name], n) => [name, free[n]]))
}

export function withShortNames(file: string, code: string, names: Map<string, string>): string {
  return eachName(file, code, (name) => names.get(name) ?? name)
}

function namesIn(source: string): Map<string, string> {
  const files = readdirSync(source, { recursive: true, encoding: 'utf8' }).filter((file) => /\.(css|svelte|ts)$/.test(file)).sort()
  return shortNames(new Map(files.map((file) => [file, readFileSync(join(source, file), 'utf8')])))
}

/** What is wrong with the names in the built files, taken together. */
export function faultIn(code: string, names: Map<string, string>): string | undefined {
  const [set, used] = [/(?<![\w-]|var\(\s*)--([a-z][\w-]*)["'`]?\s*[:,=]/g, /var\(\s*--([a-z][\w-]*)/g]
    .map((pattern) => new Set(Array.from(code.matchAll(pattern), ([, name]) => name)))
  for (const [, name] of code.matchAll(IN_STYLE)) if (names.has(name)) return `--${name} is left as a word`
  for (const name of used) if (!set.has(name)) return `var(--${name}) asks for a property that nothing sets`
  if (new Set(names.values()).size !== names.size) return 'two words have the same short name'
}

export function cssNames(source: string): Plugin {
  let names = new Map<string, string>()
  return {
    name: 'panel-css-names',
    apply: (config, { command }) => command === 'build' && !config.build?.lib,
    enforce: 'pre',
    buildStart() {
      names = namesIn(source)
    },
    transform(code, id) {
      // Svelte gives the styles of a component out again as a file of its own, `One.svelte?svelte&type=style&lang.css`.
      if (id.startsWith(source) && !id.includes('?') && /\.(css|svelte|ts)$/.test(id)) return { code: withShortNames(id, code, names), map: null }
    },
    generateBundle(_, bundle) {
      const code = Object.values(bundle).map((file) => file.type === 'chunk' ? file.code : /\.(css|html)$/.test(file.fileName) ? String(file.source) : '')
      const fault = faultIn(code.join('\n'), names)
      if (fault) this.error(`${fault}. css-names.ts says where a name may stand`)
    },
  }
}

if (import.meta.main) for (const [name, short] of namesIn(join(import.meta.dirname, 'src'))) console.log(`--${short.padEnd(3)} --${name}`)
