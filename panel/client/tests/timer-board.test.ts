import assert from 'node:assert/strict'
import { Buffer } from 'node:buffer'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import type { Component } from 'svelte'
import type { SlotControls } from '../src/core/timer-actions.ts'
import { CHIME_KEY } from '../src/core/timer-chime.ts'
import { timerBoard, type SlottedEntry, type TimerSlot } from '../src/core/timer-view.ts'

// The Timers card with a timer on it, as the display draws it. Made-up timers only.
const at = new Date(2031, 4, 6, 17, 0, 0).getTime()
const ends = (seconds: number) => new Date(at + seconds * 1000).toISOString()

function pair(slot: TimerSlot, state: string, ring: string, label: string, attributes = {}): SlottedEntry[] {
  const base = { group: 'timers', timerSlot: slot }
  return [
    { ...base, key: `t${slot}`, kind: 'timer', state, label, attributes },
    { ...base, key: `r${slot}`, kind: 'input_boolean', state: ring, label: `Ringing · ${label}`, attributes: {} },
  ]
}
const running = pair(1, 'active', 'off', 'Garlic bread in the oven', { finishes_at: ends(480), duration: '0:12:00' })
const waiting = pair(2, 'paused', 'off', 'Rice', { remaining: '0:08:00', duration: '1:30:00' })
const rung = pair(3, 'idle', 'on', 'Pasta')

const press = () => {}
const still: SlotControls = { act: {}, armed: false, sending: null, adding: 0, note: '' }
const can: Record<TimerSlot, SlotControls> = {
  1: { ...still, act: { add: press, cancel: press } }, 2: { ...still, act: { add: press, cancel: press } }, 3: { ...still, act: { stop: press } },
}

interface Drawn { build?: boolean; may?: boolean; held?: boolean; slots?: Partial<Record<TimerSlot, SlotControls>>; sound?: string }
/** The card's markup on a display that may act, before a touch, or with what the loaded buttons say. */
async function drawn(entries: SlottedEntry[], { build = true, may = true, held = false, slots, sound }: Drawn = {}): Promise<string> {
  const file = new URL('../src/views/TimerAlarm.svelte', import.meta.url)
  const inline = (code: string) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`
  const store = 'const still = value => ({ subscribe: run => (run(value), () => {}) });'
  const key = `panel${Math.random()}`
  const still_ = <T>(value: T) => ({ subscribe: (run: (value: T) => void) => { run(value); return () => {} } })
  Object.assign(globalThis, { [key]: {
    controls: slots && { view: still_({ mode: 'ready', slots: { ...can, ...slots } }) },
    chime: sound && { status: still_(sound) },
  } })
  const stubs: Record<string, string> = {
    'runtime.ts': `${store} export const session = { state: still({ cards: ${may && !held ? "['timer']" : 'undefined'} }) }, foreground = still(true), detail = still(null), homeHeld = still(${held}), now = still(${at}), storage = null, view = null`,
    'card-epoch.ts': `export const timerEpoch = () => ${held ? undefined : 1}`,
    'Icon.svelte': "export default (out, { name }) => out.push('<svg data-icon=\"' + name + '\"></svg>')",
  }
  // What loads later is put in place of nothing.
  const source = readFileSync(file, 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', build ? "'1'" : "'0'").replace('let mine = false', `let mine = ${may}`)
    .replace('$state.raw<TimerControls>()', `$state.raw(globalThis['${key}'].controls)`).replace('$state.raw<Chime>()', `$state.raw(globalThis['${key}'].chime)`)
  const code = compile(source, { filename: 'TimerAlarm.svelte', generate: 'server' }).js.code
    .replace(/from (['"])([^'"]+)\1/g, (_, quote: string, path: string) => {
      const stub = stubs[path.split('/').at(-1) ?? '']
      return `from ${quote}${stub ? inline(stub) : path.startsWith('.') ? new URL(path, file).href : import.meta.resolve(path)}${quote}`
    })
  const { default: card } = await import(inline(code)) as { default: Component<Record<string, unknown>> }
  return render(card, { props: { board: timerBoard(entries, at), count: entries.length } }).body.replace(/<!--.*?-->/g, '')
}
const words = (html: string) => html.replaceAll('&nbsp;', ' ').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim()
const buttons = (html: string) => [...html.matchAll(/<button[^>]*data-testid="([^"]+)"[^>]*?(\sdisabled)?[^>]*>([^]*?)<\/button>/g)]
  .map(([, id, , text]) => [id, words(text)])

test('each timer is one row with its name, when it is done, the time left, +1 min, cancel and a bar', async () => {
  const html = await drawn([...running, ...waiting, ...rung])
  assert.match(html, /data-rows="3"/)
  assert.deepEqual([...html.matchAll(/data-timer="(\d)" data-status="(\w+)"/g)].map(([, slot, status]) => [slot, status]), [
    ['1', 'active'], ['2', 'paused'], ['3', 'ringing'],
  ])
  assert.match(words(html), /Garlic bread in the oven 12 min · done at \d+:\d\d\s?[AP]M 8:00 \+1 min/)
  assert.match(words(html), /Rice 1 h 30 min · paused 8:00 \+1 min/)
  assert.match(words(html), /Pasta timer done Tap to stop/)
  // The words Tom saw wrapped over two lines, with a duration as a computer writes it.
  assert.doesNotMatch(html, /0:12:00|Ends /)
  const styles = readFileSync(new URL('../src/styles/timers.css', import.meta.url), 'utf8')
  assert.match(styles, /\.kt-name, \.kt \.kt-meta > span \{ overflow: hidden; text-overflow: ellipsis; white-space: nowrap; \}/)
  assert.deepEqual(buttons(html), [
    ['timer-details', ''], ['timer1-tile-add', '+1 min'], ['timer1-tile-cancel', ''], ['timer2-tile-add', '+1 min'], ['timer2-tile-cancel', ''],
    ['timer3-tile-stop', 'Pasta timer done Tap to stop'],
  ])
  assert.match(html, /aria-label="Cancel Garlic bread in the oven"/)
  assert.match(html, /scaleX\(0\.33/)
})

test('a lone timer says its buttons in words, and a second tap ends it', async () => {
  const one = await drawn(running)
  assert.match(one, /kt-lone/)
  assert.deepEqual(buttons(one).slice(1), [['timer1-tile-add', '+1 min'], ['timer1-tile-cancel', 'Cancel']])
  const armed = { slots: { 1: { ...can[1], armed: true, note: 'Tap again to cancel' } } }
  assert.match(words(await drawn(running, armed)), /Tap again to cancel 8:00 \+1 min Tap again$/)
  assert.deepEqual(buttons(await drawn([...running, ...waiting], armed))[2], ['timer1-tile-cancel', 'Cancel?'])
})

test('minutes on their way are counted on the button until the timer shows them', async () => {
  const html = await drawn(running, { slots: { 1: { ...can[1], adding: 3, sending: 'add' } } })
  assert.deepEqual(buttons(html)[1], ['timer1-tile-add', '+3 min'])
  assert.match(html, /data-testid="timer1-tile-add"[^>]*aria-busy="true"/)
})

test('a ringing timer alone fills the card, and offers sound only where it is off', async () => {
  const html = await drawn(rung, { sound: 'off' })
  assert.match(words(html), /Pasta timer done Tap anywhere on this card to stop or say “stop the timer”/)
  assert.deepEqual(buttons(html).at(-1), ['alarm-sound', 'Turn on sound'])
  assert.match(await drawn(rung, { sound: 'blocked' }), /Tap for sound/)
  for (const sound of ['on', undefined]) assert.doesNotMatch(await drawn(rung, { sound }), /alarm-sound/)
  for (const [name, said] of [['Kitchen timer 3', 'Timer 3 done'], ['Timer', 'Timer done'], ['Tea', 'Tea timer done']]) {
    assert.ok(words(await drawn(pair(3, 'idle', 'on', name))).includes(said), said)
  }
  // The stop went through and the ring still shows, or it did not go through.
  assert.match(await drawn(rung, { slots: { 3: still } }), /data-testid="timer3-tile-stop"[^>]*disabled/)
  assert.ok(words(await drawn(rung, { slots: { 3: { ...can[3], note: 'Timer changed' } } })).includes('Timer changed'))
})

test('a display that cannot act has the same rows and no button but the sheet', async () => {
  const html = await drawn([...running, ...rung], { may: false, sound: 'off' })
  assert.deepEqual(buttons(await drawn([...running, ...rung], { build: false, slots: can, sound: 'off' })), buttons(html), 'nor in a build for looking only')
  assert.deepEqual(buttons(html), [['timer-details', '']])
  assert.match(words(html), /Garlic bread in the oven 12 min · done at .+ 8:00 Pasta timer done Ringing/)
})

test('Home draws the buttons itself, and what sends loads with the first touch', () => {
  const source = readFileSync(new URL('../src/views/TimerAlarm.svelte', import.meta.url), 'utf8')
  const loaded = [...source.matchAll(/^ *import (type )?.*? from '(.+)'$/gm)].filter(([, type]) => !type).map(([, , path]) => path.split('/').at(-1))
  assert.deepEqual(loaded, ['card-epoch.ts', 'timer-facts.ts', 'Icon.svelte', 'runtime.ts', 'device-press.ts'])
  assert.deepEqual([...source.matchAll(/import\('(.+?)'\)/g)].map(([, path]) => path), ['../core/timer-send.ts', '../core/timer-chime.ts'])
  // Where the sound is on, the bell is loaded while the timer still runs, and what Stop sends with the ring itself.
  // So it is where the gateway has it on from the start.
  assert.ok(source.includes(`if (acts && (firstRing || $live.cards?.includes('chime') || storage()?.getItem('${CHIME_KEY}') === 'on')) {`))
  assert.ok(source.includes('if (acts && firstRing) code!.wake()'))
  const room = readFileSync(new URL('../src/views/ConnectedRoom.svelte', import.meta.url), 'utf8')
  assert.match(room, /\$effect\(\(\) => \{\n\s+void ringing\n\s+void import\('\.\.\/core\/timer-chime\.ts'\)/)
  // The timer a touch is for is the one on screen as the finger lands, not as it lifts or as the code arrives.
  assert.equal(source.match(/onpointerdown=\{event => press\(event, hold\(/g)?.length, 1)
  assert.match(source, /code!\.wake\(\)\n\s+const \[seen, at, act\] = \[slots, epoch, controls\?\.hold\(slot, op\)\]/)
  assert.match(source, /made\.observe\(seen\)\n\s+const late = made\.hold\(slot, op, false\)\n\s+made\.observe\(slots\)\n\s+late\(\)/)
})

test('on the way back Home the buttons are in their places before they take a press', async () => {
  const entries = [...running, ...waiting, ...rung]
  const held = await drawn(entries, { held: true })
  const ids = (html: string) => buttons(html).map(([id]) => id)
  // A timer that rang when the room opened may have been stopped since: it neither rings nor offers to stop.
  assert.deepEqual(ids(held), ids(await drawn(entries)).filter((id) => id !== 'timer3-tile-stop'))
  assert.match(words(held), /Was ringing/)
  assert.doesNotMatch(held, /kt-ring|done<|Tap to stop/)
  for (const [button] of held.matchAll(/<button[^>]*-tile-[^>]*>/g)) assert.match(button, /\sdisabled/)
  assert.deepEqual(ids(await drawn(entries, { may: false, held: true })), ['timer-details'], 'a display that cannot act gets none')
})
