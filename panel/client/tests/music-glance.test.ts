import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { compile, parse } from 'svelte/compiler'
import postcss from 'postcss'
import { hasThemeRole } from './theme-source.ts'

const client = join(import.meta.dirname, '..')
const source = readFileSync(join(client, 'src/views/MusicGlance.svelte'), 'utf8')
const group = readFileSync(join(client, 'src/views/GroupCard.svelte'), 'utf8')
const ast = parse(source, { modern: true })

test('the compact music glance uses the validated reading and opens the existing detail', () => {
  assert.doesNotThrow(() => compile(source, { filename: 'MusicGlance.svelte', generate: 'server' }))
  assert.match(source, /const playing = \$derived\(nowPlaying\(entry\)\)/)
  assert.match(group, /\{#if !music \|\| \$arrange\.on\}/)
  assert.match(group, /<MusicGlance entry=\{music\} others=\{entries\.length - 1\} note=\{playbackNote\} \/>/)
  assert.match(source, /\{entry\.label\}/)
  assert.match(source, /\{playing\.title \|\| playing\.state\}/)
  assert.match(source, /<span class="artist ell">\{playing\.artist\}<\/span>/)
  assert.match(source, /<span class="status">\{playing\.title && playing\.state\}<\/span>/)
  assert.match(source, /\{#if playing\.volume\}/)
  assert.ok(source.includes('data-width={parseInt(playing.volume)}'))
  assert.match(source, /Vol\. \{playing\.volume\}/)
  assert.match(source, /Details <span>›<\/span>/)
})

test('the card contains passive text and a static speaker, with no apparent playback or volume controls', () => {
  assert.doesNotMatch(source, /<button|<input|<audio|<video|<img|role="(?:button|slider)"|onclick|onkeydown|href=|fetch\(|WebSocket|setInterval|setTimeout|animation:|transition:/)
  assert.doesNotMatch(source, /DeviceActions|shell\/runtime|\.command\(|callService|entity_picture|media_(?:title|artist)|volume_level/)
  assert.match(source, /class="speaker" aria-hidden="true"/)
  assert.match(source, /class="level" aria-hidden="true"/)
  assert.ok(source.includes("others ? `+${others}` : ''"))
})

test('Play or Pause lies beside the Home card, only from the gated binding on Home and never while arranging', () => {
  const toggle = readFileSync(join(client, 'src/views/MusicPlayback.svelte'), 'utf8')
  const slider = readFileSync(join(client, 'src/views/VolumeSlider.svelte'), 'utf8')
  for (const [filename, text] of [['GroupCard', group], ['MusicPlayback', toggle], ['VolumeSlider', slider]]) {
    assert.deepEqual(compile(text, { filename: filename + '.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [], filename)
  }
  assert.match(group, /<\/button>\s*\{#if import\.meta\.env\.VITE_PANEL_CONTROLS === '1' && music && \$route\.kind === 'home' && !\$arrange\.on\}\s*<MusicPlayback entry=\{music\} report=/,
    'only the controls build mounts the sibling, so a press cannot open the detail')
  assert.match(toggle, /report\(action\?\.note\)\s+return \(\) => report\(\)/)
  assert.match(group, /class:shared=\{playbackNote !== undefined\}/)
  assert.match(source, /<span class="refusal ell">\{note\}<\/span>/)
  const store = readFileSync(join(client, 'src/shell/control-store.ts'), 'utf8')
  const grants = readFileSync(join(client, 'src/core/device-grants.ts'), 'utf8')
  assert.doesNotMatch(group + toggle + store + grants, /^\s*import [^\n]*shell\/controls/m, 'room controls stay on demand')
  assert.doesNotMatch(toggle + store + grants, /\bimport\s*\(/, 'mounting music never fetches an on-demand sheet')
  assert.match(store, /import\.meta\.env\.VITE_PANEL_CONTROLS !== '1' \|\| !active \|\| !\('sendGranted' in client\)/)
  assert.match(toggle, /controlStore<Pick<DeviceControls, 'playback'>>\(bindGrants\)/)
  assert.match(toggle, /const action = \$derived\(\$controls\?\.playback\(entry\)\)/)
  assert.match(slider, /class="volume-fill" data-width=\{shown\}/)
  assert.doesNotMatch(slider, /style[:=]|attr\(data-width/)
  assert.match(readFileSync(join(client, 'src/styles/glance.css'), 'utf8'), /\.detail \.volume-fill \{ width: attr\(data-width %\)/)
  assert.match(toggle, /\{#key entry\.key\}\s*\{#if action\}\s*<button/)
  assert.match(toggle, /disabled=\{!action\.enabled\} aria-busy=\{action\.pending\}/)
  assert.match(toggle, /onclick=\{event => invoke\(event, action\?\.invoke\)\}/)
})

test('scoped styles contain the content and use existing theme roles', () => {
  const style = postcss.parse(ast.css?.content.styles ?? '')
  const rules = new Map<string, Record<string, string>>()
  style.walkRules((rule) => {
    const declarations: Record<string, string> = {}
    rule.walkDecls((declaration) => {
      declarations[declaration.prop] = declaration.value
      assert.doesNotMatch(declaration.value, /#[\da-f]{3,8}\b|rgb\(|hsl\(/i)
      for (const [, token] of declaration.value.matchAll(/var\((--[\w-]+)\)/g)) assert.ok(hasThemeRole(token), token)
    })
    rules.set(rule.selector, { ...rules.get(rule.selector), ...declarations })
  })
  assert.equal(rules.get('.music')?.overflow, 'hidden')
  assert.equal(rules.get('.music')?.['min-height'], '0')
  assert.equal(rules.get('.words')?.['min-width'], '0')
  assert.equal(rules.get('.words span:empty')?.display, 'none', 'absent fields occupy no row or gap')
  assert.equal(rules.get('.words')?.['overflow-y'], 'auto')
  const sheet = readFileSync(join(client, 'src/styles/glance.css'), 'utf8')
  assert.ok(sheet.includes('width: attr(data-width %)'))
})
