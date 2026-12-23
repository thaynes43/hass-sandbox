import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { compile, parse } from 'svelte/compiler'
import postcss from 'postcss'
import { hasThemeRole } from './theme-source.ts'

const client = join(import.meta.dirname, '..')
const view = (name: string) => readFileSync(join(client, `src/views/${name}.svelte`), 'utf8')
const source = view('MusicGlance')
const group = view('GroupCard')
const deck = view('MusicDeck')
const tile = view('MusicTile')
const acts = readFileSync(join(client, 'src/core/music-home.ts'), 'utf8')
const css = (text: string) => postcss.parse(parse(text, { modern: true }).css?.content.styles ?? '')

function rule(text: string, selector: string, within = '') {
  const found: Record<string, string> = {}
  css(text).walkRules((each) => {
    const parent = each.parent?.type === 'atrule' ? (each.parent as postcss.AtRule).params : ''
    if (each.selector === selector && parent === within) each.walkDecls((item) => { found[item.prop] = item.value })
  })
  return found
}

test('the card names the track, artist and speaker, and the rest of it opens the Music sheet', () => {
  for (const [name, text] of [['MusicGlance', source], ['GroupCard', group]]) {
    assert.deepEqual(compile(text, { filename: name + '.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [], name)
  }
  assert.match(group, /\{:else if music && !\$arrange\.on\}\s*<MusicGlance entry=\{music\} count=\{entries\.length\} \/>/)
  assert.match(source, /<span class="track">\{playing\.title \|\| entry\.label\}<\/span>/)
  assert.match(source, /\{#if playing\.title\}<span class="source">\{entry\.label\}<\/span>\{\/if\}/)
  assert.match(source, /<span class="artist" role="status">\{told \|\| said\}<\/span>/)
  assert.match(source, /onclick=\{\(\) => detail\.set\(\{ title: 'Music', group: 'music' \}\)\}/)
  assert.doesNotMatch(source, /fetch\(|callService|entity_picture|media_(?:title|artist)|<img|https?:/)
})

test('a long title takes two lines before it is cut, in every layout that has the room', () => {
  assert.equal(rule(source, '.track')['-webkit-line-clamp'], '2')
  assert.equal(rule(source, '.track')['overflow-wrap'], 'anywhere')
  css(source).walkDecls('-webkit-line-clamp', (item) => assert.notEqual(item.value, '1'))
})

test('a cover comes from the gateway and stays until the next one is here', () => {
  assert.match(source, /<Icon name="speaker" \/>\s*\{#if entry\.art\}<Photo art keep revision=\{entry\.art\} \/>\{\/if\}/)
  // On its way: the cover that is up stays. Refused: none, so the speaker shows.
  assert.match(view('Photo'), /last = current \? \$held\.get\(revision\)\?\.src \?\? \(keep \? last : ''\) : ''/)
})

test('the front card has the launch and every control, on 48px keys, for a display with grants only', () => {
  for (const key of ['previous', 'toggle', 'next', 'mute']) assert.ok(deck.includes(`'${key}')}`), key)
  assert.match(tile, /^<MusicLaunch address=\{launcher\} wake=\{touch\.wake\} \/>$/m, 'the launch does not depend on what the speaker is doing')
  assert.match(deck, /<VolumeSlider/)
  assert.equal(rule(deck, '.deck')['--key'], '48px')
  assert.equal(rule(view('MusicLaunch'), '.launch')['min-height'], '48px')
  assert.match(source, /\{#if acts && MusicTile\}\{#key entry\.key\}<MusicTile/)
  // The rows are there before the controls load, so nothing moves when they do.
  assert.match(rule(source, '.acts')['grid-template'], /^minmax\(0, 1fr\) 48px 54px \//)
})

test('a press shows at once and stays marked until the speaker reports it', () => {
  assert.match(deck, /aria-busy=\{view\.pending === op\}/)
  assert.match(deck, /const muted = \$derived\(view\.pending === 'mute' \|\| \(view\.pending !== 'unmute' && player\.muted === true\)\)/)
  assert.ok(rule(deck, "[aria-busy='true']").animation)
  assert.match(view('VolumeSlider'), /const shown = \$derived\(draft \?\? \(pending \? view\.wanted : undefined\) \?\? volume\.value\)/)
  assert.ok(rule(view('VolumeSlider'), "[aria-busy='true'] .volume-fill::after").border)
})

test('a covered or offline card sends nothing and looks it', () => {
  assert.match(tile, /'grants' in \$live && view\.current \|\| restingPlayer\(entry, 'grants' in \$live\)/)
  assert.match(acts, /\[session\.state, detail, themeOpen, arrange, foreground, assistant\]\.map\(layer => layer\.subscribe\(next\.sync\)\)/)
  // A press counts only in the session it was made in.
  assert.match(tile, /at !== undefined && at === tileEpoch\(\)/)
  assert.equal(tile.match(/touch\.press\(.*, here\(\)\)/g)?.length, 2)
  const actions = readFileSync(join(client, 'src/core/card-actions.ts'), 'utf8')
  assert.match(actions, /^ {2}music: \['read', 'previous', 'play', 'pause', 'next', 'volume', 'mute', 'unmute'\],$/m, 'power stays in the sheet, with its confirmation')
  assert.match(actions, /if \(!tileOps\[name\]\.includes\(String\(body\.op\)\)\) throw new Error\('rejected'\)/)
})

test('scoped styles use the shared card shape and existing theme roles', () => {
  for (const text of [source, deck, view('MusicLaunch'), view('MusicAssistant'), view('VolumeSlider'), view('MusicControls')]) {
    const own = new Set<string>()
    css(text).walkDecls(/^--/, (item) => void own.add(item.prop))
    css(text).walkDecls((item) => {
      assert.doesNotMatch(item.value, /#[\da-f]{3,8}\b|rgb\(|hsl\(/i)
      for (const [, token] of item.value.matchAll(/var\((--[\w-]+)\)/g)) {
        assert.ok(hasThemeRole(token) || own.has(token) || ['--key', '--knob', '--pad'].includes(token), token)
      }
    })
  }
  assert.equal(rule(source, '.group.speaker').padding, undefined)
  assert.equal(rule(source, '.cover')['border-radius'], 'var(--inner)')
})
