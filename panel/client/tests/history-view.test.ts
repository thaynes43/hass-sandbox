import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import type { Entry } from '../src/core/view-model.ts'

// Every label and reading is made up. The answer is put in place of the one the component would read, so nothing is sent.
const given = globalThis as unknown as { picture?: object | null; touched: number; linked: { grants?: object[] } }
// The state of the connection. A display that controls has grants.
const linked: { grants?: object[] } = given.linked = { grants: [{}] }
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    const module = (source: string) => ({ format: 'module' as const, shortCircuit: true, source })
    if (pathname.endsWith('/shell/runtime.ts')) {
      return module("import { writable } from 'svelte/store'; export const foreground = writable(true); export const session = { state: writable(globalThis.linked) }")
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    let source = readFileSync(fileURLToPath(url), 'utf8')
    for (const [from, to] of pathname.endsWith('/History.svelte')
      ? [['$state.raw<Picture | null>()', '$state.raw<Picture | null | undefined>(globalThis.picture)'], ['$state.raw(-1)', '$state.raw(globalThis.touched)']] : []) {
      assert.ok(source.includes(from), from)
      source = source.replace(from, to)
    }
    return module(compile(source, { filename: pathname, generate: 'server' }).js.code)
  },
})
const { default: View } = await import('../src/views/History.svelte')

const entry = { key: 'k', group: 'x', kind: 'sensor', state: 'on', label: 'Made-up device', attributes: {} } as unknown as Entry
function shown(picture: object | null | undefined, props: { few?: boolean; plain?: boolean; title?: string } = {}, touched = -1, of = entry) {
  Object.assign(given, { picture, touched })
  const { body } = render(View, { props: { entry: of, ...props } })
  return { body, text: body.replace(/<!--.*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim() }
}
const DAY = {
  note: 'Low 60° · High 70° · Changed 2 hours ago', line: ['M0,9L1,9V100H0Z', 'M0,9L1,9', 'M0,5H300'],
  bars: [[0, 50, 'var(--high)', 'Idle', 'var(--ink)'], [50, 2, 'var(--muted)', '', 'var(--ink)'], [52, 48, 'var(--warm)', 'Heating', 'var(--surface)']], marks: [[23.6, '6 PM'], [48.6, '12 AM']],
  points: [[50, '3:00 AM · 60° · Idle'], [100, '9:00 AM · 70° · Heating']], rows: [['var(--warm)', 'Heating', '8:00 AM · now'], ['var(--muted)', 'Unavailable', '7:00 AM · 1 h']],
}

test('the picture is shown as it came: the note, three paths, the bars, the hours and the changes', () => {
  const { body, text } = shown(DAY)
  assert.equal(text, 'Last 24 hours Low 60° · High 70° · Changed 2 hours ago Idle Heating 6 PM 12 AM Heating 8:00 AM · now Unavailable 7:00 AM · 1 h')
  assert.deepEqual([...body.matchAll(/ d="([^"]+)"/g)].map(match => match[1]), DAY.line)
  assert.match(body, /style="left: 52%; width: 48%; background: var\(--warm\); color: var\(--surface\);">Heating</)
  assert.match(body, /class="dot[^"]*" style="background: var\(--warm\);"><\/span>(?:<!--.*?-->)*<span class="grow[^"]*">Heating</)
  assert.match(shown(DAY, { title: 'Front door' }).text, /^Front door Low/)
})

test('a finger reads the point it is before', () => {
  assert.deepEqual([0, 49.9, 50, 99].map(at => shown(DAY, {}, at).text.slice(14, 34)), ['3:00 AM · 60° · Idle', '3:00 AM · 60° · Idle', '9:00 AM · 70° · Heat', '9:00 AM · 70° · Heat'])
  assert.match(shown(DAY, {}, 50).body, /class="finger[^"]*" style="left: 50%;"/)
  assert.ok(!shown(DAY).body.includes('finger'))
})

test('a long day shows the latest changes and offers the rest', () => {
  const rows = Array.from({ length: 60 }, (_, index) => ['var(--primary)', 'Motion ' + index, 'now'])
  const { body, text } = shown({ note: '', rows })
  assert.equal(body.match(/class="dot/g)?.length, 12)
  assert.match(text, /^Last 24 hours Earlier changes Motion 0 .* Motion 11 now$/)
  assert.ok(!shown({ note: '', rows: rows.slice(0, 12) }).text.includes('Earlier'))
  // A sheet in the middle of the screen has room for three.
  assert.match(shown({ note: '', rows }, { few: true }).text, /Earlier changes Motion 0 now Motion 1 now Motion 2 now$/)
  assert.ok(!shown({ note: '', rows: rows.slice(0, 3) }, { few: true }).text.includes('Earlier'))
})

test('a sheet in the middle has every part it will need before the answer, and none when there is none', () => {
  const of = (kind: string, unit?: string) => ({ ...entry, kind, attributes: { unit_of_measurement: unit } }) as unknown as Entry
  const parts = (item: Entry, picture: object | null | undefined) => ['<svg', 'class="bar', 'class="log'].map(part => shown(picture, { few: true }, -1, item).body.includes(part))
  const answers = [undefined, { note: 'No readings' }, { note: 'The history did not load.' }]
  for (const [item, expected] of [[of('sensor', '°F'), [true, false, false]], [of('light'), [false, true, true]], [of('climate'), [true, true, true]]] as const) {
    for (const picture of answers) assert.deepEqual(parts(item, picture), expected, item.kind)
    assert.equal(shown(null, { few: true }, -1, item).text, '')
  }
  assert.deepEqual(parts(of('sensor', '°F'), { note: '', line: DAY.line }), [true, false, false])
  assert.equal(shown(undefined, { few: true }).text, 'Last 24 hours Loading…')
})

test('only an answer with bars shows one, and the place of the others stays', () => {
  const bar = (picture: object | undefined) => shown(picture, { few: true }).body.match(/<div class="bar[^>]*>/)?.[0]
  for (const note of ['Too many changes to show', 'The history did not load.']) assert.match(bar({ note }) ?? '', / none"/, note)
  // Before the answer it holds the place in sight, a day without a change is one, and a failed read keeps the last.
  for (const picture of [undefined, { note: 'Changed 3 days ago', bars: [] }, { ...DAY, note: 'The history did not load.' }]) {
    assert.doesNotMatch(bar(picture) ?? 'none', /none/)
  }
})

test('a thermostat gives a display that only looks its temperature, and no empty bar that would say it rested', () => {
  const thermostat = { ...entry, kind: 'climate' } as Entry, cooled = { note: 'Low 66° · High 69°', line: DAY.line.slice(0, 2), marks: DAY.marks }
  const parts = (picture: object | undefined, few: boolean) => ['<svg', 'class="bar', 'class="log'].map(part => shown(picture, { few }, -1, thermostat).body.includes(part))
  assert.deepEqual(parts(cooled, true), [true, true, true])
  for (const grants of [undefined, []]) {
    linked.grants = grants
    try {
      for (const picture of [undefined, cooled]) assert.deepEqual(parts(picture, true), [true, false, false], 'as high before the answer as after it')
      assert.deepEqual(parts(cooled, false), [true, false, false])
      // A control display that has lost its connection keeps the bars it has. Anything else is as before.
      assert.deepEqual(parts(DAY, true), [true, true, true])
      assert.match(shown(DAY, { few: true }).body, /class="bar/)
    } finally { linked.grants = [{}] }
  }
})

test('a row of the Board is the frame its flaps showed', () => {
  const { body } = shown({ note: '1 message', rows: [['', 'HI'.padEnd(132), '8:00 AM · 2 h'], ['', 'Not reported', '7:00 AM · 1 h']] })
  assert.equal(body.match(/data-testid="board-frame"/g)?.length, 1)
  assert.ok(!body.includes('class="dot'), 'a frame has no color of its own')
  assert.match(body, /aria-label="HI"/)
  // Nothing is drawn over the hours there, so no room is kept for it.
  assert.ok(!body.includes('class="field') && shown(DAY).body.includes('class="field'))
})

test('nothing shows before the answer and where the gateway has none for this display', () => {
  for (const none of [undefined, null]) assert.equal(shown(none).text, '')
})

test('a tile has only its line, or the reason there is none', () => {
  assert.match(shown({ note: '', line: DAY.line }, { plain: true }).body, /class="plain/)
  assert.match(shown({ note: 'No readings for the last 3 hours' }, { plain: true }).text, /No readings for the last 3 hours$/)
})

test('the last hour stays on one line at the edge, and a tile does not cover the line it draws', () => {
  const styles = (name: string) => readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8').split('<style>')[1]
  assert.match(styles('History'), /\.mark\b[^{}]*\{[^}]*white-space: nowrap/)
  // The tile is positioned, so whatever comes after it without a position lies under it.
  assert.match(styles('DeviceTile'), /position: relative/)
  assert.match(styles('RoomBank'), /:global\(\.plain\) \{[^}]*position: relative/)
})
