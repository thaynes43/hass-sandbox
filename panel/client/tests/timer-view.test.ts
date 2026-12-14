import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { parse } from 'svelte/compiler'
import { cardOrder } from '../src/core/card.ts'
import { countdownFallback, useTimerBoard, hasTimerSlots, timerBoard, type SlottedEntry, type TimerSlot } from '../src/core/timer-view.ts'
import { isCountingDown, type AttributeValue, type Entry } from '../src/core/view-model.ts'

// Synthetic data only. Keys are opaque: nothing in them says which timer or indicator they are.
const at = new Date(2031, 4, 6, 17, 0, 0).getTime()

function entry(
  key: string,
  kind: string,
  state: string | null,
  label: string,
  timerSlot?: number,
  attributes: Record<string, AttributeValue> = {},
): Entry {
  const made: Entry = { key, label, group: 'timers', kind, state, attributes }
  return timerSlot === undefined ? made : ({ ...made, timerSlot } as SlottedEntry)
}

function pair(
  slot: TimerSlot,
  timerState: string | null,
  ringState: string | null,
  label = `Sample ${slot}`,
  attributes: Record<string, AttributeValue> = {},
): Entry[] {
  // Key order is deliberately unrelated to slot order.
  return [
    entry(`q${9 - slot}x`, 'input_boolean', ringState, label, slot),
    entry(`m${7 - slot}z`, 'timer', timerState, label, slot, attributes),
  ]
}

function ends(seconds: number): string {
  return new Date(at + seconds * 1000).toISOString()
}

function texts(board: ReturnType<typeof timerBoard>): string[] {
  return board.slots.flatMap(({ name, value, note, ringText }) => [name, value, note, ringText])
}

test('idle timers with indicators off are quiet and show no row', () => {
  const board = timerBoard([...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'off'), ...pair(3, 'idle', 'off')], at)
  assert.deepEqual(board.slots.map(({ slot, status, value, tone }) => [slot, status, value, tone]), [
    [1, 'idle', 'Idle', 'idle'], [2, 'idle', 'Idle', 'idle'], [3, 'idle', 'Idle', 'idle'],
  ])
  assert.deepEqual(board.rows, [])
  assert.equal(board.quiet, true)
  assert.deepEqual(board.others, [])
  assert.deepEqual(board.slots.map(({ ringText }) => ringText), ['Not ringing', 'Not ringing', 'Not ringing'])
})

test('a running timer counts down from the end the gateway sent, against the supplied clock', () => {
  const entries = pair(2, 'active', 'off', 'Pasta', { finishes_at: ends(272), duration: '0:05:00' })
  const [row] = timerBoard(entries, at).rows
  assert.deepEqual([row.slot, row.status, row.name, row.value, row.tone], [2, 'active', 'Pasta', '4:32', 'on'])
  assert.match(row.note, /^Ends .+ · of 0:05:00$/)
  assert.equal(row.key, entries[1].key)
  assert.equal(timerBoard(entries, at + 1000).rows[0].value, '4:31')
  assert.equal(timerBoard(entries, at + 272_000).rows[0].value, '0:00')
  assert.equal(timerBoard(entries, at + 999_000).rows[0].value, '0:00')
  // The shell's clock ticks each second for exactly this entry.
  assert.equal(isCountingDown(entries[1]), true)
  assert.equal(timerBoard(entries, at).quiet, false)
})

test('a running timer with no end shows what was sent and never invents a time', () => {
  const left = timerBoard(pair(1, 'active', 'off', 'Eggs', { remaining: '0:03:10' }), at).rows[0]
  assert.deepEqual([left.status, left.value, left.note], ['active', '0:03:10', ''])
  const bare = timerBoard(pair(1, 'active', 'off', 'Eggs'), at).rows[0]
  assert.deepEqual([bare.status, bare.value, bare.note], ['active', 'Active', ''])
  const garbled = timerBoard(pair(1, 'active', 'off', 'Eggs', { finishes_at: 'soon' }), at).rows[0]
  assert.equal(garbled.value, 'Active')
})

test('a paused timer shows the time left, and says paused either way', () => {
  const known = timerBoard(pair(3, 'paused', 'off', 'Bread', { remaining: '0:12:00', duration: '0:30:00' }), at)
  assert.deepEqual(
    known.rows.map(({ slot, status, name, value, note, tone }) => [slot, status, name, value, note, tone]),
    [[3, 'paused', 'Bread', '0:12:00', 'Paused', 'idle']],
  )
  assert.equal(known.rows[0].value, timerBoard(pair(3, 'paused', 'off', 'Bread', { remaining: '0:12:00' }), at + 60_000).rows[0].value)
  const bare = timerBoard(pair(3, 'paused', 'off', 'Bread'), at).rows[0]
  assert.deepEqual([bare.value, bare.note], ['Paused', ''])
  assert.equal(known.quiet, false)
})

test('a ringing indicator outranks every timer state and takes its name from its own label', () => {
  for (const timerState of ['idle', 'active', 'paused', 'unavailable', 'unknown', null, 'odd']) {
    const entries = pair(1, timerState, 'on', 'Roast', { finishes_at: ends(60), remaining: '0:01:00' })
    const board = timerBoard(entries, at)
    assert.deepEqual(
      board.rows.map(({ status, name, value, note, tone, key, ringText }) => [status, name, value, note, tone, key, ringText]),
      [['ringing', 'Roast', 'Ringing', '', 'on', entries[0].key, 'Ringing']],
      String(timerState),
    )
    assert.equal(board.quiet, false)
  }
})

test('several timers list ringing first, then running, paused and unread, each by slot number', () => {
  const mixed = timerBoard(
    [
      ...pair(1, 'paused', 'off', 'Rice', { remaining: '0:08:00' }),
      ...pair(2, 'active', 'off', 'Tea', { finishes_at: ends(90) }),
      ...pair(3, 'idle', 'on', 'Cake'),
    ],
    at,
  )
  assert.deepEqual(mixed.rows.map(({ slot, status, name, value }) => [slot, status, name, value]), [
    [3, 'ringing', 'Cake', 'Ringing'], [2, 'active', 'Tea', '1:30'], [1, 'paused', 'Rice', '0:08:00'],
  ])
  assert.deepEqual(mixed.slots.map(({ slot }) => slot), [1, 2, 3])

  const ties = timerBoard([...pair(3, 'active', 'on'), ...pair(1, 'idle', 'on'), ...pair(2, 'unavailable', 'off')], at)
  assert.deepEqual(ties.rows.map(({ slot, status }) => [slot, status]), [[1, 'ringing'], [3, 'ringing'], [2, 'unknown']])

  const one = timerBoard([...pair(1, 'idle', 'off'), ...pair(2, 'active', 'off', 'Tea', { finishes_at: ends(5) }), ...pair(3, 'idle', 'off')], at)
  assert.deepEqual(one.rows.map(({ slot }) => slot), [2])
  assert.ok(mixed.rows.length <= 3 && ties.rows.length <= 3)
})

test('each slot reads only its own timer and indicator', () => {
  const entries = [
    ...pair(1, 'idle', 'on', 'First'),
    ...pair(2, 'active', 'off', 'Second', { finishes_at: ends(600) }),
    ...pair(3, 'idle', 'off', 'Third'),
  ]
  // The same entries in another order give the same board.
  for (const list of [entries, [...entries].reverse(), [entries[3], entries[0], entries[5], entries[2], entries[1], entries[4]]]) {
    const board = timerBoard(list, at)
    assert.deepEqual(board.slots.map(({ slot, status, name }) => [slot, status, name]), [
      [1, 'ringing', 'First'], [2, 'active', 'Second'], [3, 'idle', 'Third'],
    ])
    for (const view of board.slots) {
      assert.equal((view.timer as SlottedEntry).timerSlot, view.slot)
      assert.equal((view.ring as SlottedEntry).timerSlot, view.slot)
      assert.equal(view.timer.kind, 'timer')
      assert.equal(view.ring.kind, 'input_boolean')
    }
  }
  // Turning one indicator off changes that slot and no other.
  const quieter = timerBoard([...pair(1, 'idle', 'off', 'First'), ...entries.slice(2)], at)
  assert.deepEqual(quieter.slots.map(({ status }) => status), ['idle', 'active', 'idle'])
})

test('no opaque key or helper ID reaches the words on the board', () => {
  const entries = [
    ...pair(1, 'active', 'off', 'Soup', { finishes_at: ends(30), duration: '0:01:00' }),
    ...pair(2, 'idle', 'on', 'Pie'),
    ...pair(3, 'unavailable', 'unknown', 'Sample 3'),
    entry('h4name', 'input_text', 'Soup', 'Sample name'),
  ]
  const board = timerBoard(entries, at)
  const shown = texts(board)
  for (const { key } of entries) {
    for (const text of shown) assert.equal(text.includes(key), false, `${key} in ${text}`)
  }
  // Names are labels, exactly as sent.
  assert.deepEqual(board.slots.map(({ name }) => name), ['Soup', 'Pie', 'Sample 3'])
  assert.deepEqual(board.rows.map(({ key }) => key), [entries[2].key, entries[1].key, entries[5].key])
})

test('an unread timer or indicator is never idle, silent or quiet', () => {
  const cases: [string | null, string | null, string, string][] = [
    ['idle', 'unavailable', 'Unavailable', 'Ringing not reported'],
    ['idle', null, 'Unavailable', 'Ringing not reported'],
    ['idle', 'unknown', 'Unknown', 'Ringing not reported'],
    ['idle', 'maybe', 'Unknown', 'Ringing not reported'],
    ['unavailable', 'off', 'Unavailable', ''],
    [null, 'off', 'Unavailable', ''],
    ['unknown', 'off', 'Unknown', ''],
    ['odd', 'off', 'Unknown', ''],
    [null, null, 'Unavailable', ''],
  ]
  for (const [timerState, ringState, value, note] of cases) {
    const board = timerBoard([...pair(1, timerState, ringState), ...pair(2, 'idle', 'off')], at)
    const label = `${timerState}/${ringState}`
    assert.deepEqual(board.rows.map(({ slot, status, value, note, tone }) => [slot, status, value, note, tone]), [
      [1, 'unknown', value, note, 'na'],
    ], label)
    assert.equal(board.quiet, false, label)
  }
  // A running or paused timer is still shown as such when only its indicator is unread.
  const running = timerBoard(pair(1, 'active', 'unavailable', 'Tea', { finishes_at: ends(61) }), at)
  assert.deepEqual([running.rows[0].status, running.rows[0].value, running.slots[0].ringText], ['active', '1:01', 'Unavailable'])
  assert.equal(timerBoard(pair(1, 'paused', null), at).rows[0].status, 'paused')
})

test('only a complete pair is a slot, and everything else stays in the list of others', () => {
  const lone = entry('a1', 'timer', 'active', 'Lone', 1)
  const noTimer = entry('a2', 'input_boolean', 'on', 'No timer', 2)
  const badSlot = [entry('a3', 'timer', 'active', 'Bad', 4), entry('a4', 'input_boolean', 'on', 'Bad', 4)]
  const zero = [entry('a5', 'timer', 'active', 'Zero', 0), entry('a6', 'input_boolean', 'on', 'Zero', 0)]
  const incomplete = [lone, noTimer, ...badSlot, ...zero]
  const board = timerBoard(incomplete, at)
  assert.deepEqual([board.slots, board.rows, board.quiet], [[], [], false])
  assert.deepEqual(board.others, incomplete)
  assert.equal(hasTimerSlots(incomplete), false)

  const doubled = [...pair(3, 'idle', 'off'), entry('a7', 'timer', 'active', 'Extra', 3)]
  assert.deepEqual(timerBoard(doubled, at).slots, [])
  assert.deepEqual(timerBoard(doubled, at).others, doubled)
  const twoRings = [...pair(3, 'idle', 'off'), entry('a8', 'input_boolean', 'on', 'Extra', 3)]
  assert.deepEqual(timerBoard(twoRings, at).slots, [])
  const wrongKinds = [entry('a9', 'timer', 'idle', 'Both', 1), entry('b1', 'timer', 'idle', 'Both', 1)]
  assert.deepEqual(timerBoard(wrongKinds, at).slots, [])
  const sensor = [entry('b2', 'timer', 'idle', 'Odd', 1), entry('b3', 'binary_sensor', 'on', 'Odd', 1)]
  assert.deepEqual(timerBoard(sensor, at).slots, [])

  // A broken slot never hides or quiets a good one.
  const mixed = [lone, ...pair(2, 'idle', 'off')]
  assert.deepEqual(timerBoard(mixed, at).slots.map(({ slot }) => slot), [2])
  assert.deepEqual(timerBoard(mixed, at).others, [lone])
  assert.equal(hasTimerSlots(mixed), true)
  assert.equal(useTimerBoard(mixed), false)
  assert.equal(useTimerBoard(incomplete), false)
  assert.equal(useTimerBoard(pair(1, 'idle', 'off')), true)
  assert.equal(hasTimerSlots([]), false)
  assert.equal(timerBoard([], at).quiet, false)
})

test('every entry is on the detail board once: in its slot or among the others', () => {
  const helpers = [
    entry('n1', 'input_text', 'Soup', 'Sample name 1'),
    entry('n2', 'input_text', '', 'Sample name 2'),
    entry('n3', 'input_text', 'unknown', 'Sample name 3'),
    entry('x1', 'timer', 'active', 'Spare timer', undefined, { finishes_at: ends(45) }),
    entry('x2', 'input_boolean', 'on', 'Spare indicator'),
  ]
  const entries = [...pair(1, 'idle', 'off'), helpers[0], ...pair(2, 'unknown', 'unavailable'), ...helpers.slice(1), ...pair(3, 'paused', 'off')]
  const frozen = Object.freeze([...entries])
  const board = timerBoard(frozen, at)
  const placed = [...board.slots.flatMap(({ timer, ring }) => [timer, ring]), ...board.others]
  assert.equal(placed.length, entries.length)
  assert.deepEqual(new Set(placed), new Set(entries))
  assert.deepEqual(board.others, helpers)
  // Idle and unread slots are on the board too, though only one of them has a row on the card.
  assert.deepEqual(board.slots.map(({ slot, status }) => [slot, status]), [[1, 'idle'], [2, 'unknown'], [3, 'paused']])
  // An unmarked running timer or lit indicator is not a slot and does not ring the board.
  assert.deepEqual(board.rows.map(({ slot, status }) => [slot, status]), [[3, 'paused'], [2, 'unknown']])
  assert.deepEqual(frozen, entries)
})

test('the countdown takes the card only while every slot is idle and silent', () => {
  const countdown: Entry[] = [
    { key: 'c1', label: 'Sample countdown', group: 'countdown', kind: 'sensor', state: '12 days to go', attributes: {} },
    { key: 'c2', label: 'Sample second', group: 'countdown', kind: 'sensor', state: '3 weeks to go', attributes: {} },
  ]
  const plan = countdownFallback(countdown)
  assert.equal(plan.lead, null)
  assert.deepEqual(plan.rows.map(({ entry }) => entry.key), ['c1', 'c2'])
  assert.equal(plan.hidden, 0)
  assert.ok(plan.rows.every(({ lines }) => lines >= 1))
  assert.deepEqual(countdownFallback([]).rows, [])
  // The plain card's order is untouched by the board.
  const entries = [...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'off')]
  assert.equal(timerBoard(entries, at).quiet, true)
  assert.equal(timerBoard([...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'on')], at).quiet, false)
  assert.equal(timerBoard([...pair(1, 'idle', 'off'), ...pair(2, 'paused', 'off')], at).quiet, false)
  assert.equal(timerBoard([...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'unavailable')], at).quiet, false)
  assert.equal(cardOrder(entries).length, entries.length)
})

interface MarkupNode {
  type?: string
  name?: string
  [key: string]: unknown
}

function elements(file: string): { names: string[]; attributes: string[]; source: string } {
  const source = readFileSync(new URL(`../src/views/${file}`, import.meta.url), 'utf8')
  const names: string[] = []
  const attributes: string[] = []
  const walk = (node: unknown): void => {
    if (Array.isArray(node)) return node.forEach(walk)
    if (node === null || typeof node !== 'object') return
    const { type, name } = node as MarkupNode
    if (type === 'RegularElement' && typeof name === 'string') names.push(name)
    if ((type === 'Attribute' || type === 'StyleDirective') && typeof name === 'string') attributes.push(name)
    for (const [key, value] of Object.entries(node)) if (key !== 'loc' && key !== 'metadata') walk(value)
  }
  walk(parse(source, { filename: file, modern: true }).fragment)
  return { names, attributes, source }
}

test('the card part is spans only, and neither part sets a style, schedules or sends anything', () => {
  const glance = elements('TimerGlance.svelte')
  assert.ok(glance.names.length > 0)
  assert.deepEqual([...new Set(glance.names)], ['span'])
  const detail = elements('TimerDetail.svelte')
  const allowed = new Set(['div', 'section', 'article', 'h2', 'p', 'dl', 'dt', 'dd'])
  assert.deepEqual(detail.names.filter((name) => !allowed.has(name)), [])
  assert.match(detail.source, /data-testid="timer-detail"/)
  assert.equal(detail.source.match(/data-testid="detail-\{/g)?.length, 3)
  assert.ok(detail.names.filter((name) => name === 'h2').length >= 3)
  for (const { attributes, source } of [glance, detail]) {
    assert.equal(attributes.some((name) => /^(?:style|on\w+)$/.test(name)), false)
    assert.equal(/setTimeout|setInterval|requestAnimationFrame|fetch\(|WebSocket|\.send\(|callService|url\(|@keyframes|animation|transition/.test(source), false)
    assert.equal(/\.key\.|\.key\[|split\(|match\(|RegExp|startsWith|endsWith/.test(source), false)
  }
})
