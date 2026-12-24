import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { faultIn, KEPT, shortNames, withShortNames } from '../css-names.ts'

const root = join(import.meta.dirname, '..')
const read = (folder: string, kind: RegExp) => new Map(readdirSync(join(root, folder), { recursive: true, encoding: 'utf8' })
  .filter(file => kind.test(file) && !file.includes('node_modules') && !file.includes('.venv')).sort()
  .map(file => [file, readFileSync(join(root, folder, file), 'utf8')]))
const sources = read('src', /\.(css|svelte|ts)$/)

test('a name gets the same letters wherever it may stand, and nothing else changes', () => {
  const css = '.card--wide { --edge: 1px; border: var(--edge) solid var(--line, red); }\n@container style(--edge: 1px) { a { --line: blue } }'
  const view = `<script>const step = style.getPropertyValue('--edge'); if (--line && --edge.tries) i--; const flag = '--edge-case'</script>
    <i class="card--line" style:--edge={line} style:--line="{at}%" style:color={on ? 'var(--line)' : null} style:--edge></i>
    <style>i { color: var(--line); &.a--edge { --edge: 2px } }</style>`
  const names = shortNames(new Map([['one.css', css], ['Two.svelte', view]]))
  assert.deepEqual([...names], [['edge', 'a'], ['line', 'b'], ['edge-case', 'c']])
  assert.equal(withShortNames('one.css', css, names), '.card--wide { --a: 1px; border: var(--a) solid var(--b, red); }\n@container style(--a: 1px) { a { --b: blue } }')
  assert.equal(withShortNames('Two.svelte', view, names), `<script>const step = style.getPropertyValue('--a'); if (--line && --edge.tries) i--; const flag = '--c'</script>
    <i class="card--line" style:--a={line} style:--b="{at}%" style:color={on ? 'var(--b)' : null} style:--a></i>
    <style>i { color: var(--b); &.a--edge { --a: 2px } }</style>`)
})

test('each word has short letters of its own, and the words that others use stay', () => {
  const names = shortNames(sources)
  assert.ok(names.size > 100)
  assert.equal(new Set(names.values()).size, names.size)
  for (const short of names.values()) assert.match(short, /^[a-z]{1,2}$/)
  for (const word of KEPT) assert.ok(word.length > 2 && !names.has(word), word)
  // `--y` is a word of the sources, so it is no short name of another one: a text read twice comes out the same.
  assert.ok(names.has('y'))
  for (const short of names.values()) assert.ok(!names.has(short), short)
  // The order of the files does not matter, so the same sources give the same build.
  assert.deepEqual([...shortNames(new Map([...sources].reverse()))], [...names])
})

test('no name is left as a word, or put together from parts', () => {
  const names = shortNames(sources)
  let built = ''
  for (const [file, code] of sources) {
    assert.doesNotMatch(code, /['"`]--['"`$]/, file)
    built += withShortNames(file, code, names)
  }
  // `&& --press.tries` counts down. It is no name.
  built = built.replace(/(&& |!)--[\w.]+/g, '')
  assert.equal(faultIn(built, names), undefined)
  const [[word, short]] = names
  assert.equal(faultIn(`${built} a { color: var(--${word}) }`, names), `--${word} is left as a word`)
  assert.equal(faultIn(`${built} a { color: var(--zzz) }`, names), 'var(--zzz) asks for a property that nothing sets')
  assert.equal(faultIn(`${built} a { color: var( --zzz, red) }`, names), 'var(--zzz) asks for a property that nothing sets')
  assert.equal(faultIn('', new Map([['one', 'a'], ['two', 'a']])), 'two words have the same short name')
  // The class of an element is no name, and a script or an inline style sets one like a stylesheet does.
  assert.equal(faultIn(`b--${word}{color:var(--${short})}f(e,{"--${short}":1})`, names), undefined)
})

test('a name that the gateway sends or a browser test uses stays a word', () => {
  const names = shortNames(sources)
  const uses = [...read('../gateway/panel_gateway', /\.py$/), ...read('../runtime', /\.(py|cjs|mjs)$/), ...read('../tools', /\.(cjs|mjs)$/)]
  const found = uses.flatMap(([file, code]) => code.split('\n').flatMap(line =>
    [...line.matchAll(line.includes('cssText') ? /--([a-z][\w-]*)/g : /(?:Property(?:Value)?\(['"`]|var\()--([a-z][\w-]*)/g)].map(([, name]) => ({ file, name }))))
  for (const name of ['snap-step', 'span']) assert.ok(found.some(use => use.name === name), name)
  assert.deepEqual(found.filter(({ name }) => names.has(name)), [], 'Add the name to KEPT in css-names.ts')
})
