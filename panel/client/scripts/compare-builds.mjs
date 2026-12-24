import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { analyze } from 'eslint-scope'
import { parse } from 'espree'

// Are the scripts of two builds the same programs, the names of variables aside? For a build step that only names
// things in another way: make one build with it and one without, and compare them. Both parsers come with ESLint.

/** The program as a list. A variable is a number, by its first place. Every other name, text and number is itself. */
export function outline(code) {
  const program = parse(code, { ecmaVersion: 'latest', sourceType: 'module', range: true })
  const variables = new Map(), numbers = new Map(), list = []
  for (const scope of analyze(program, { ecmaVersion: 2022, sourceType: 'module' }).scopes) {
    // A class has its name twice, outside and inside itself. The first one, outside, is what the others use.
    for (const variable of scope.variables) for (const name of variable.identifiers) if (!variables.has(name)) variables.set(name, variable)
    for (const { identifier, resolved } of scope.references) if (resolved) variables.set(identifier, resolved)
  }
  const other = ({ imported, exported }) => (imported ?? exported)?.name ?? 'default'
  const walk = (node) => {
    if (Array.isArray(node)) {
      list.push('[')
      node.forEach(walk)
      list.push(']')
    } else if (!node || typeof node !== 'object' || node instanceof RegExp) {
      list.push(`${typeof node} ${node}`)
    } else if (variables.has(node)) {
      const variable = variables.get(node)
      if (!numbers.has(variable)) numbers.set(variable, numbers.size)
      list.push(`variable ${numbers.get(variable)}`)
    } else if (node.specifiers?.length) {
      // The order in a list of imports or exports says nothing.
      list.push(node.type, node.source?.value)
      for (const specifier of node.specifiers.toSorted((a, b) => (other(a) < other(b) ? -1 : 1))) {
        list.push(specifier.type, other(specifier))
        walk(specifier.local)
      }
    } else {
      for (const [key, value] of Object.entries(node)) {
        if (['start', 'end', 'range', 'shorthand'].includes(key)) continue
        list.push(key)
        walk(value)
      }
    }
  }
  walk(program)
  return list
}

/** Each script by its source, with the other scripts named by theirs: a hash changes with every name. */
function scripts(directory) {
  const names = new Map()
  for (const { file, src, name } of Object.values(JSON.parse(readFileSync(join(directory, '.vite/manifest.json'), 'utf8')))) {
    if (file.endsWith('.js')) names.set(file.split('/').at(-1), src ?? name)
  }
  return new Map([...names].map(([file, source]) => {
    const code = [...names].reduce((text, [from, to]) => text.replaceAll(from, to), readFileSync(join(directory, 'assets', file), 'utf8'))
    return [source, outline(code.replace(/\d+\.\d+\.\d+\+[0-9a-f]{12}/g, 'version'))]
  }))
}

export function compareBuilds(first, second) {
  const [a, b] = [scripts(first), scripts(second)]
  return [...new Set([...a.keys(), ...b.keys()])].map((name) => {
    const [x, y] = [a.get(name), b.get(name)]
    if (!x || !y) return { name, difference: 'only in one build' }
    const at = x.length === y.length ? x.findIndex((part, i) => part !== y[i]) : [...x, undefined].findIndex((part, i) => part !== y[i])
    return { name, difference: at < 0 ? undefined : `${x.slice(at - 8, at + 4).join(' ')} | ${y.slice(at - 8, at + 4).join(' ')}` }
  })
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const rows = compareBuilds(process.argv[2], process.argv[3])
  for (const { name, difference } of rows) console.log(`${difference ? 'DIFFERS' : 'same   '} ${name}${difference ? ` — ${difference}` : ''}`)
  process.exitCode = rows.some(({ difference }) => difference) ? 1 : 0
}
