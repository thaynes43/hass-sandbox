import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { mkdirSync, mkdtempSync, rmSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'

const cli = fileURLToPath(new URL('../scripts/check-bundle.mjs', import.meta.url))

function fixture(t) {
  const repo = mkdtempSync(join(tmpdir(), 'panel-leakage-'))
  t.after(() => rmSync(repo, { recursive: true, force: true }))
  const cwd = join(repo, 'panel', 'client')
  mkdirSync(join(cwd, 'src'), { recursive: true })
  mkdirSync(join(cwd, 'dist', 'assets'), { recursive: true })
  const write = (name, content) => writeFileSync(join(cwd, name), content)
  write('index.html', '<script type="module" src="/src/main.ts"></script>')
  write('src/main.ts', 'export {}')
  write('dist/index.html', '<script type="module" src="./assets/main.js"></script>')
  write('dist/assets/main.js', 'export {}')
  execFileSync('git', ['init', '--quiet', repo])
  execFileSync('git', ['add', '--', 'index.html', 'src'], { cwd })
  return {
    write,
    // The rows a real build has for the views that must open without a sheet's file.
    views: (sheet = {}) => {
      mkdirSync(join(cwd, 'dist', '.vite'))
      write('dist/.vite/manifest.json', JSON.stringify({ ...sheet, ...Object.fromEntries(['views/Theme.svelte', 'views/Diagnostics.svelte', 'shell/arrange.ts'].map((name) =>
        [`src/${name}`, { file: 'assets/main.js', name }])) }))
    },
    remove: (name) => rmSync(join(cwd, name), { recursive: true, force: true }),
    link: (name, target) => symlinkSync(target, join(cwd, name)),
    run: (...args) => spawnSync(process.execPath, [cli, ...args], { cwd, encoding: 'utf8' }),
  }
}

test('checks tracked source and built files, while ignoring untracked source', (t) => {
  const input = fixture(t)
  input.views()
  input.write('dist/assets/main.js', 'const labels = ["Basic controls", "basic settings", "Bearer information", "Requires Bearer authentication.", "bearer well-known"]')
  input.write('src/untracked.ts', 'const apiKey = "SYNTHETIC_UNTRACKED"')
  input.write('src/main.ts', 'console.error("Panel module faulted", error); const path = "/?theme=night"')
  const { status, stdout, stderr } = input.run()
  assert.equal(status, 0)
  assert.match(stdout, /source files 2, bundle files 3/) // The third is the build's manifest.
  assert.equal(stderr, '')
})

test('the CLI reports each load and the packaged total even when the package exceeds its limit', (t) => {
  const input = fixture(t)
  input.views({ sheet: { file: 'assets/sheet.js', name: 'sheet' } })
  input.write('dist/assets/main.js', 'export const open = () => import("./sheet.js")')
  input.write('dist/assets/sheet.js', 'export {}')
  const { status, stdout, stderr } = input.run('--packaged-limit=1')
  assert.equal(status, 1)
  assert.match(stdout, /Home gzip bytes — JS \d+, CSS 0, total \d+/)
  assert.match(stdout, /On-demand gzip bytes — assets\/sheet.js, JS \d+, CSS 0, total \d+/)
  assert.match(stdout, /Packaged gzip bytes — JS \d+, CSS 0, total \d+ \(limit 1\)/)
  assert.match(stderr, /Packaged bundle total is/)
  assert.equal(input.run('--packaged-limit=150000').status, 0)
  assert.equal(input.run('--packaged-limit=NaN').status, 1)
})

test('the CLI refuses a proof build of svelte-runtime.ts, however small', (t) => {
  const input = fixture(t)
  input.views()
  input.write('dist/assets/main.js', 'globalThis.__PANEL_SVELTE_PROOF__ = new Map()')
  const { status, stderr } = input.run()
  assert.equal(status, 1)
  assert.match(stderr, /This is a proof build/)
})

for (const [label, file, content, category] of [
  ['basic authorization', 'dist/assets/main.js', 'const x = "Basic dGVzdDp0ZXN0"', 'credential literals'],
  ['bearer literal', 'src/main.ts', 'const x = "Bearer SYNTHETIC_CANARY"', 'credential literals'],
  ['credential assignment', 'src/main.ts', 'const accessToken = "SYNTHETIC_CANARY"', 'credential literals'],
  ['named HA token', 'src/main.ts', 'const HASS_LONG_LIVED_ACCESS_TOKEN = "SYNTHETIC_CANARY"', 'credential literals'],
  ['token format in generated JS', 'dist/assets/main.js', `const x="ghp_${'0'.repeat(36)}"`, 'credential literals'],
  ['URL userinfo in source HTML', 'index.html', '<a href="//demo:SYNTHETIC_CANARY@example.invalid/">', 'sensitive URLs'],
  ['URL query in generated HTML', 'dist/index.html', '<a href="/demo?access_token=SYNTHETIC_CANARY">', 'sensitive URLs'],
  ['webhook path in generated map', 'dist/assets/main.js.map', '{"sourcesContent":["/api/webhook/SYNTHETIC_CANARY"]}', 'sensitive URLs'],
  ['URL construction', 'src/main.ts', 'url.searchParams.set("token", SYNTHETIC_CANARY)', 'sensitive URLs'],
  ['logging credential variables', 'src/main.ts', 'console["debug"](\n  format("SYNTHETIC_CANARY"),\n  config.accessToken\n)', 'sensitive logging'],
]) {
  test(`rejects ${label} with redacted output`, (t) => {
    const input = fixture(t)
    input.write(file, content)
    const { status, stdout, stderr } = input.run()
    assert.equal(status, 1)
    assert.match(stdout, /^Leakage coverage — source files 2, bundle files [23]\n$/)
    assert.match(stderr, new RegExp(`${category} 1`))
    assert.doesNotMatch(stdout + stderr, /SYNTHETIC_CANARY|ghp_|example\.invalid|assets\/|main\.ts/)
  })
}

test('rejects a tracked source directory replaced with a symlink', (t) => {
  const input = fixture(t)
  input.remove('src')
  input.link('src', 'dist/assets')
  input.write('dist/assets/main.ts', 'export {}')
  const { status, stdout, stderr } = input.run()
  assert.equal(status, 1)
  assert.equal(stdout, '')
  assert.equal(stderr.trim(), 'Leakage check — source input incomplete')
})

for (const [file, category] of [
  ['index.html', 'source input incomplete'],
  ['src/main.ts', 'source input incomplete'],
  ['dist', 'bundle input incomplete'],
  ['dist/index.html', 'bundle input incomplete'],
  ['dist/assets/main.js', 'bundle input incomplete'],
]) {
  test(`rejects missing ${file} with redacted output`, (t) => {
    const input = fixture(t)
    input.remove(file)
    const { status, stdout, stderr } = input.run()
    assert.equal(status, 1)
    assert.equal(stdout, '')
    assert.equal(stderr.trim(), `Leakage check — ${category}`)
  })
}
