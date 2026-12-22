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
  assert.match(group, /<MusicGlance entry=\{music\} others=\{Math\.max\(0, entries\.length - 1\)\} control=\{!!playback\} note=\{playback\?\.note\} \/>/)
  assert.match(source, /\{entry\.label\}/)
  assert.match(source, /\{playing\.title \|\| playing\.state\}/)
  assert.match(source, /\{#if playing\.artist\}<span class="artist ell">\{playing\.artist\}<\/span>\{\/if\}/)
  assert.match(source, /\{#if playing\.title\}<span class="status">\{playing\.state\}<\/span>\{\/if\}/)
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
  assert.match(source, /\{#if others\}<span class="others">\+\{others\}<\/span>\{\/if\}/)
})

test('Play or Pause lies beside the Home card, only from the gated binding on Home and never while arranging', () => {
  assert.doesNotThrow(() => compile(group, { filename: 'GroupCard.svelte', generate: 'client' }))
  const card = group.indexOf('</button>')
  assert.ok(card > 0 && group.indexOf('class="playback"') > card, 'a sibling, so a press cannot open the detail')
  assert.equal(group.match(/<button/g)?.length, 2)
  assert.match(group, /const playable = \$derived\(!!music && \$route\.kind === 'home'\)/)
  assert.match(group, /if \(import\.meta\.env\.VITE_PANEL_CONTROLS === '1' && playable\) \{/)
  assert.match(group, /const playback = \$derived\(music && !\$arrange\.on \? controls\?\.playback\(music\) : undefined\)/)
  assert.match(group, /import type \{ DeviceControls \}/)
  assert.doesNotMatch(group, /^\s*import [^\n]*shell\/controls/m, 'Home never loads the binding up front')
  assert.match(group, /disabled=\{!playback\.enabled\} aria-busy=\{playback\.pending\}/)
  assert.match(group, /onclick=\{\(event\) => invoke\(event, playback\.invoke\)\}/)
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
  assert.equal(rules.get('.words')?.['overflow-y'], 'auto')
  const sheet = readFileSync(join(client, 'src/styles/glance.css'), 'utf8')
  assert.ok(sheet.includes('width: attr(data-width %)'))
})
