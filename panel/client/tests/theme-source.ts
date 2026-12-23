import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import postcss from 'postcss'
import { PALETTES } from '../src/core/theme-choices.ts'

// Read the global stylesheets in application order so a missing import also fails the role checks.
const src = join(import.meta.dirname, '..', 'src')
const main = readFileSync(join(src, 'main.ts'), 'utf8')
const imports = [...main.matchAll(/^import ['"](\.\/styles\/[\w-]+\.css)['"]/gm)]
export const stylesheet = postcss.parse(imports.map(([, path]) => readFileSync(join(src, path), 'utf8')).join('\n'))

export function rulesFor(selector: string): postcss.Rule[] {
  const rules: postcss.Rule[] = []
  stylesheet.walkRules((rule) => {
    if (rule.selectors.includes(selector)) rules.push(rule)
  })
  return rules
}

export const paletteRules = new Map(PALETTES.map(({ id }) => {
  const rules = rulesFor(`[data-palette='${id}']`)
  assert.equal(rules.length, 1, `one block for ${id}`)
  return [id, rules[0]]
}))

function tokens(rule: postcss.Rule): string[] {
  return rule.nodes.flatMap((node) => (node.type === 'decl' && node.prop.startsWith('--') ? [node.prop] : []))
}

const shared = rulesFor(':root').filter((rule) => rule.selector === ':root').flatMap(tokens)
const roles = [...paletteRules.values()].map(tokens)

export function hasThemeRole(token: string): boolean {
  return shared.includes(token) || roles.every((palette) => palette.includes(token))
}
