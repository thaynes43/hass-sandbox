import assert from 'node:assert/strict'
import { test } from 'node:test'

interface Link { rel: string; crossOrigin: string | null; href: string; onload?: () => void; onerror?: () => void; remove(): void }

const HERE = 'https://panel.test/assets/index-1.js'
const at = (name: string) => new URL(name, HERE).href

/** A page with the links its HTML carries. Each test loads the module afresh. */
async function page(links: string[] = ['index.css']) {
  const all: Link[] = []
  const make = (href = ''): Link => ({ rel: '', crossOrigin: null, href, remove() { all.splice(all.indexOf(this), 1) } })
  all.push(...links.map(name => make(at(name))))
  const document = { querySelectorAll: () => [...all], createElement: () => make(), head: { append: (link: Link) => all.push(link) } }
  Object.defineProperty(globalThis, 'document', { value: document, configurable: true })
  const { loadView } = await import(`../src/shell/load-view.ts?${Math.random()}`) as typeof import('../src/shell/load-view.ts')
  const link = (name: string) => all.find(item => item.href === at(name))!
  return { all, link, load: (needs?: string[], view = async () => 'view') => loadView(view, needs, HERE) }
}
const turn = () => new Promise(resolve => setImmediate(resolve))

test('a view waits for its styles, and its scripts are only asked for ahead of time', async () => {
  const { all, link, load } = await page()
  let shown = ''
  const opened = load(['view.js', 'view.css']).then(name => { shown = name })
  assert.deepEqual(all.slice(1).map(({ rel, crossOrigin, href }) => ({ rel, crossOrigin, href })), [
    { rel: 'modulepreload', crossOrigin: '', href: at('view.js') },
    { rel: 'stylesheet', crossOrigin: '', href: at('view.css') },
  ])
  await turn()
  assert.equal(shown, '', 'not without its styles')
  link('view.css').onload!()
  await opened
  assert.equal(shown, 'view')
})

test('names without an address are relative to the file of the loader', async () => {
  const { all } = await page()
  const { loadView } = await import('../src/shell/load-view.ts')
  await loadView(async () => 'view', ['./view.js'])
  assert.equal(all.at(-1)!.href, new URL('../src/shell/view.js', import.meta.url).href)
})

test('each file is asked for once, also by two views at the same time', async () => {
  const { all, link, load } = await page()
  const both = Promise.all([load(['a.js', 'sheet.css']), load(['b.js', 'sheet.css'])])
  assert.equal(all.length, 4)
  link('sheet.css').onload!()
  assert.deepEqual(await both, ['view', 'view'])
  await load(['a.js', 'sheet.css'])
  assert.equal(all.length, 4)
})

test('the styles of the page are not linked again behind those of the views', async () => {
  const { all, load } = await page(['index.css', 'font.woff2'])
  assert.equal(await load(['index.css']), 'view')
  assert.equal(await load(), 'view')
  assert.equal(all.length, 2)
})

test('styles that did not load fail the view, and the next attempt asks for them again', async () => {
  const { all, link, load } = await page()
  const opened = load(['view.js', 'view.css'])
  link('view.css').onerror!()
  await assert.rejects(opened, /Could not load https:\/\/panel\.test\/assets\/view\.css/)
  assert.deepEqual(all.map(({ href }) => href), [at('index.css'), at('view.js')])
  const again = load(['view.js', 'view.css'])
  link('view.css').onload!()
  assert.equal(await again, 'view')
})

test('a view that fails to load rejects with its own reason', async () => {
  const { load } = await page()
  await assert.rejects(load([], async () => { throw new Error('offline') }), /^Error: offline$/)
})
