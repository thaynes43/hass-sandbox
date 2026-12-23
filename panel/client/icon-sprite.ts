import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import type { Plugin } from 'vite'

/**
 * Icon geometry for every browser. `src/shell/Icon.svelte` declares each shape
 * as a `d: path()` style rule, which some browsers (Safari) do not apply, so
 * the icons there are blank. The build turns the declared rules into real path
 * data: one inert `<path>` per shape in a hidden sprite written into the built
 * page, and a component whose path takes its `d` attribute from that sprite.
 * The style rules are dropped from the build, so no geometry is left in CSS.
 * A drawing that the gateway sends (`path`) needs no shape here and goes first.
 *
 * Nothing is fetched or injected at run time: the sprite is static markup in
 * the page, made only of ids and path data that match the patterns below.
 */

const ICON = fileURLToPath(new URL('./src/shell/Icon.svelte', import.meta.url))
const MARKUP = '<path data-icon={name} data-set={set} d={path} />'
const RULE = /^path(\[data-set\])?\[data-icon(?:="([a-z-]+)")?\] \{ d: path\("(M[\d\s.,MLHVCSQTAZmlhvcsqtaz-]+)"\); \}$/
/** Sprite ids: `icon` and `subject` are the neutral shapes, `icon-<name>` and `subject-<name>` the named ones. */
const LOOKUP = "(document.getElementById(`${set ?? 'icon'}-${name}`) ?? document.getElementById(set ?? 'icon'))?.getAttribute('d')"

export function iconBuild(source: string): { component: string; sprite: string } {
  const style = /<style>([\s\S]*)<\/style>/.exec(source)
  if (!style || source.split(MARKUP).length !== 2) throw new Error('Icon.svelte: expected one icon path and one style block')

  const shapes = new Map<string, string>()
  for (const line of style[1].split('\n').map((line) => line.trim())) {
    if (!line || /^\/\*.*\*\/$/.test(line)) continue
    const rule = RULE.exec(line)
    if (!rule) throw new Error(`Icon.svelte: not a static path rule: ${line.slice(0, 60)}`)
    const id = [rule[1] ? 'subject' : 'icon', ...(rule[2] ? [rule[2]] : [])].join('-')
    if (shapes.has(id)) throw new Error(`Icon.svelte: shape declared twice: ${id}`)
    shapes.set(id, rule[3])
  }
  if (!shapes.has('icon') || !shapes.has('subject')) throw new Error('Icon.svelte: a neutral shape is missing')

  const paths = [...shapes].map(([id, d]) => `<path id="${id}" d="${d}"/>`).join('')
  return {
    component: source.replace(style[0], '').replace(MARKUP, MARKUP.replace('{path}', `{path ?? ${LOOKUP}}`)),
    sprite: `<div hidden><svg>${paths}</svg></div>`,
  }
}

/** Compiles the built icon component and writes its sprite at the start of the page body, in dev and in the build. */
export function iconSprite(): Plugin {
  return {
    name: 'panel-icon-sprite',
    enforce: 'pre',
    transform(code, id) {
      if (id === ICON.replaceAll('\\', '/')) return { code: iconBuild(code).component, map: null }
    },
    transformIndexHtml(html) {
      if (html.split('<body>').length !== 2) throw new Error('index.html: expected one <body>')
      return html.replace('<body>', `<body>\n    ${iconBuild(readFileSync(ICON, 'utf8')).sprite}`)
    },
  }
}
