import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { checkBundle } from '../scripts/check-bundle.mjs'

function fixture(t) {
  const directory = mkdtempSync(join(tmpdir(), 'panel-bundle-'))
  t.after(() => rmSync(directory, { recursive: true, force: true }))
  mkdirSync(join(directory, 'assets'))
  writeFileSync(join(directory, 'index.html'), '<script src="/assets/main.js"></script>')
  writeFileSync(join(directory, 'assets', 'main.js'), 'export {}')
  return directory
}

test('counts compressed output in nested asset directories', (t) => {
  const directory = fixture(t)
  writeFileSync(join(directory, 'assets', 'style.css'), 'body {}')
  const { js, css, total } = checkBundle(directory)
  assert.ok(js > 0 && css > 0 && total > js + css)
})

test('rejects a missing index', (t) => {
  const directory = fixture(t)
  rmSync(join(directory, 'index.html'))
  assert.throws(() => checkBundle(directory), { code: 'ENOENT' })
})

test('rejects empty JavaScript output', (t) => {
  const directory = fixture(t)
  writeFileSync(join(directory, 'assets', 'main.js'), '')
  assert.throws(() => checkBundle(directory), /no nonempty JavaScript/)
})

for (const [asset, name, bytes] of [
  ['js', 'large.js', 65_000],
  ['css', 'large.css', 17_000],
  ['total', 'large.bin', 155_000],
]) {
  test(`rejects output over the ${asset} ceiling`, (t) => {
    const directory = fixture(t)
    writeFileSync(join(directory, 'assets', name), randomBytes(bytes))
    assert.throws(() => checkBundle(directory), new RegExp(`Bundle ${asset} is`))
  })
}
