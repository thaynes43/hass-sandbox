import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { parse } from 'svelte/compiler'
import { cardOrder } from '../src/core/card.ts'
import { EVERYDAY_LAYOUT } from '../src/core/layout.ts'
import {
  countdownFallback, countdownReady, hasTimerSlots, timerBoard, timerCard, useTimerBoard, type SlottedEntry, type TimerSlot,
} from '../src/core/timer-view.ts'
import { isCountingDown, type AttributeValue, type Entry } from '../src/core/view-model.ts'
import { assertFactCard } from './fact-card-source.ts'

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
  return board.slots.flatMap(({ name, value, total, note, ringText }) => [name, value, total, note, ringText])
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
  assert.equal(row.total, '5 min')
  assert.match(row.note, /^done at \d{1,2}:\d\d\s?[AP]M$/)
  assert.ok(Math.abs(row.share - 28 / 300) < 1e-9)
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
  assert.deepEqual([left.status, left.value, left.note], ['active', '3:10', ''])
  const bare = timerBoard(pair(1, 'active', 'off', 'Eggs'), at).rows[0]
  assert.deepEqual([bare.status, bare.value, bare.note], ['active', 'Active', ''])
  const garbled = timerBoard(pair(1, 'active', 'off', 'Eggs', { finishes_at: 'soon' }), at).rows[0]
  assert.equal(garbled.value, 'Active')
})

test('the length of a timer reads as people say it, whatever Home Assistant wrote', () => {
  for (const [duration, total] of [
    ['0:00:45', '45 sec'], ['0:12:00', '12 min'], ['0:12:30', '13 min'], ['0:59:40', '1 h'], ['1:00:00', '1 h'], ['1:30:00', '1 h 30 min'],
    ['1 day, 2:00:00', '26 h'], ['0:00:00', ''], ['12 min', ''],
  ]) {
    const [row] = timerBoard(pair(1, 'active', 'off', 'Eggs', { duration, finishes_at: ends(10) }), at).rows
    assert.equal(row.total, total, duration)
    assert.ok(row.share >= 0 && row.share <= 1, duration)
  }
  // An hour or more shows its hours, and a fraction of a second is not lost time.
  assert.equal(timerBoard(pair(1, 'paused', 'off', 'Eggs', { remaining: '1:06:39.250000' }), at).rows[0].value, '1:06:40')
})

test('a paused timer shows the time left, and says paused either way', () => {
  const known = timerBoard(pair(3, 'paused', 'off', 'Bread', { remaining: '0:12:00', duration: '0:30:00' }), at)
  assert.deepEqual(
    known.rows.map(({ slot, status, name, value, total, note, tone, share }) => [slot, status, name, value, total, note, tone, share]),
    [[3, 'paused', 'Bread', '12:00', '30 min', 'paused', 'idle', 0.6]],
  )
  assert.equal(known.rows[0].value, timerBoard(pair(3, 'paused', 'off', 'Bread', { remaining: '0:12:00' }), at + 60_000).rows[0].value)
  const bare = timerBoard(pair(3, 'paused', 'off', 'Bread'), at).rows[0]
  assert.deepEqual([bare.value, bare.note], ['Paused', ''])
  const cases: Record<string, AttributeValue>[] = [
    { remaining: '0:12:00' }, { remaining: '0:12:00', duration: '' }, { remaining: '0:12:00', duration: 1800 },
  ]
  for (const attributes of cases) {
    const { total, note, share } = timerBoard(pair(3, 'paused', 'off', 'Bread', attributes), at).rows[0]
    assert.deepEqual([total, note, share], ['', 'paused', 0])
  }
  assert.equal(known.quiet, false)
})

test('a running or paused timer outranks an indicator left on, which stays reported on the detail board', () => {
  const entries = pair(1, 'active', 'on', 'Roast', { finishes_at: ends(60) })
  const [row] = timerBoard(entries, at).rows
  assert.deepEqual([row.status, row.value, row.key, row.ringText], ['active', '1:00', entries[1].key, 'Ringing'])
  const [paused] = timerBoard(pair(1, 'paused', 'on', 'Roast', { remaining: '0:01:00' }), at).rows
  assert.deepEqual([paused.status, paused.value, paused.ringText], ['paused', '1:00', 'Ringing'])
})

test('a ringing indicator outranks every other timer state and takes its name from its own label', () => {
  for (const timerState of ['idle', 'unavailable', 'unknown', null, 'odd']) {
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

test('several timers keep their own places, so a ring never moves a button under a finger', () => {
  const mixed = timerBoard(
    [
      ...pair(1, 'paused', 'off', 'Rice', { remaining: '0:08:00' }),
      ...pair(2, 'active', 'off', 'Tea', { finishes_at: ends(90) }),
      ...pair(3, 'idle', 'on', 'Cake'),
    ],
    at,
  )
  assert.deepEqual(mixed.rows.map(({ slot, status, name, value }) => [slot, status, name, value]), [
    [1, 'paused', 'Rice', '8:00'], [2, 'active', 'Tea', '1:30'], [3, 'ringing', 'Cake', 'Ringing'],
  ])
  assert.deepEqual(mixed.slots.map(({ slot }) => slot), [1, 2, 3])

  const ties = timerBoard([...pair(3, 'active', 'on'), ...pair(1, 'idle', 'on'), ...pair(2, 'unavailable', 'off')], at)
  assert.deepEqual(ties.rows.map(({ slot, status }) => [slot, status]), [[1, 'ringing'], [2, 'unknown'], [3, 'active']])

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
  assert.deepEqual(board.rows.map(({ key }) => key), [entries[1].key, entries[2].key, entries[5].key])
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
  assert.deepEqual(board.rows.map(({ slot, status }) => [slot, status]), [[2, 'unknown'], [3, 'paused']])
  assert.deepEqual(frozen, entries)
})

function countdownEntry(key: string, state: string | null, label = 'Sample countdown'): Entry {
  return { key, label, group: 'countdown', kind: 'sensor', state, attributes: {} }
}

const allQuiet = (): Entry[] => [...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'off'), ...pair(3, 'idle', 'off')]

test('the countdown plan lists the countdown entries and leaves the plain card order alone', () => {
  const countdown = [countdownEntry('c1', '12 days to go'), countdownEntry('c2', '3 weeks to go', 'Sample second')]
  const plan = countdownFallback(countdown)
  assert.deepEqual(plan.rows.map(({ entry }) => entry.key), ['c1', 'c2'])
  assert.equal(plan.hidden, 0)
  assert.ok(plan.rows.every(({ lines }) => lines >= 1))
  assert.deepEqual(countdownFallback([]).rows, [])
  const entries = allQuiet()
  assert.equal(cardOrder(entries).length, entries.length)
})

test('only three verified slots, all idle and silent, are quiet', () => {
  assert.equal(timerBoard(allQuiet(), at).quiet, true)
  assert.equal(timerBoard([...allQuiet()].reverse(), at).quiet, true)
  // A name helper is neither a timer nor an indicator, so it does not unsettle the board.
  const named = [...allQuiet(), entry('n1', 'input_text', 'Soup', 'Sample name')]
  assert.deepEqual([timerBoard(named, at).quiet, timerBoard(named, at).whole], [true, true])

  // One or two slots, however idle, do not say what the missing ones are doing.
  const partial: Entry[][] = [
    pair(1, 'idle', 'off'), pair(2, 'idle', 'off'), pair(3, 'idle', 'off'),
    [...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'off')],
    [...pair(1, 'idle', 'off'), ...pair(3, 'idle', 'off')],
    [...pair(2, 'idle', 'off'), ...pair(3, 'idle', 'off')],
  ]
  for (const entries of partial) {
    const board = timerBoard(entries, at)
    const label = board.slots.map(({ slot }) => slot).join()
    assert.deepEqual([board.rows.length, board.quiet, board.whole], [0, false, true], label)
    assert.ok(board.slots.every(({ status }) => status === 'idle'), label)
  }

  // Any one slot that is running, paused, ringing or unread ends the quiet, whichever slot it is.
  const loud: [string | null, string | null][] = [
    ['active', 'off'], ['paused', 'off'], ['idle', 'on'], ['active', 'on'],
    ['unknown', 'off'], ['unavailable', 'off'], [null, 'off'], ['odd', 'off'],
    ['idle', 'unknown'], ['idle', 'unavailable'], ['idle', null], ['idle', 'maybe'], [null, null],
  ]
  for (const [timerState, ringState] of loud) {
    for (const slot of [1, 2, 3] as const) {
      const entries = ([1, 2, 3] as const).flatMap((each) => each === slot ? pair(each, timerState, ringState) : pair(each, 'idle', 'off'))
      const board = timerBoard(entries, at)
      const label = `${slot}:${timerState}/${ringState}`
      assert.equal(board.quiet, false, label)
      assert.deepEqual(board.rows.map((row) => row.slot), [slot], label)
    }
  }
  assert.equal(timerBoard([], at).quiet, false)
})

test('a timer or indicator outside a slot is never quiet, and keeps the plain card', () => {
  const countdown = [countdownEntry('c1', '12 days to go')]
  const strays: Entry[] = [
    entry('x1', 'timer', 'active', 'Spare timer', undefined, { finishes_at: ends(45) }),
    entry('x2', 'timer', 'idle', 'Spare timer'),
    entry('x3', 'timer', 'unavailable', 'Spare timer'),
    entry('x4', 'input_boolean', 'on', 'Spare indicator'),
    entry('x5', 'input_boolean', 'off', 'Spare indicator'),
    entry('x6', 'input_boolean', null, 'Spare indicator'),
    // Marked for a slot that already has its pair: the slot is no longer a pair.
    entry('x7', 'timer', 'idle', 'Extra', 3),
    entry('x8', 'input_boolean', 'off', 'Extra', 2),
    // Marked with a slot number the board does not have.
    entry('x9', 'timer', 'idle', 'Fourth', 4),
  ]
  for (const stray of strays) {
    for (const entries of [[...allQuiet(), stray], [stray, ...allQuiet()]]) {
      const board = timerBoard(entries, at)
      assert.deepEqual([board.quiet, board.whole], [false, false], stray.key)
      assert.ok(board.others.includes(stray), stray.key)
      assert.equal(timerCard(entries, countdown, at), null, stray.key)
      assert.equal(useTimerBoard(entries), false, stray.key)
    }
  }
  assert.equal(timerCard([], countdown, at), null)
  assert.equal(timerCard([entry('n1', 'input_text', 'Soup', 'Sample name')], countdown, at), null)
})

test('the countdown stands in only for a quiet board, and only with something to read', () => {
  const ready = [countdownEntry('c1', '12 days to go'), countdownEntry('c2', 'unavailable', 'Sample second')]
  const quiet = timerCard(allQuiet(), ready, at)
  assert.ok(quiet?.stand)
  assert.deepEqual(quiet.stand, countdownFallback(ready))
  assert.deepEqual(quiet.stand.rows.map(({ entry }) => entry.key), ['c1', 'c2'])
  assert.deepEqual([quiet.board.quiet, quiet.board.rows.length, quiet.board.slots.length], [true, 0, 3])
  // The board the card hands on is the one a direct reading gives.
  assert.deepEqual(quiet.board, timerBoard(allQuiet(), at))

  // No countdown, or none that can be read, leaves the quiet board on the card under its own name.
  assert.equal(countdownReady(ready), true)
  for (const state of [null, 'unavailable', 'unknown', '', '   ', 'idle', ' Idle ', 'stale', 'error', 'failed']) {
    const unread = [countdownEntry('c1', state), countdownEntry('c2', state)]
    assert.equal(countdownReady(unread), false, String(state))
    const card = timerCard(allQuiet(), unread, at)
    assert.deepEqual([card?.stand, card?.board.quiet], [null, true], String(state))
  }
  assert.equal(countdownReady([]), false)
  assert.deepEqual([timerCard(allQuiet(), [], at)?.stand, timerCard(allQuiet(), [], at)?.board.quiet], [null, true])

  // One or two slots still show what is running, and never the countdown, idle or not.
  const one = timerCard(pair(2, 'active', 'off', 'Tea', { finishes_at: ends(90) }), ready, at)
  assert.deepEqual([one?.stand, one?.board.rows.map(({ slot, value }) => [slot, value])], [null, [[2, '1:30']]])
  const two = timerCard([...pair(1, 'idle', 'on', 'Cake'), ...pair(3, 'paused', 'off', 'Rice', { remaining: '0:08:00' })], ready, at)
  assert.deepEqual([two?.stand, two?.board.rows.map(({ slot, status }) => [slot, status])], [null, [[1, 'ringing'], [3, 'paused']]])
  for (const entries of [pair(1, 'idle', 'off'), [...pair(1, 'idle', 'off'), ...pair(2, 'idle', 'off')]]) {
    const card = timerCard(entries, ready, at)
    assert.deepEqual([card?.stand, card?.board.quiet, card?.board.rows.length], [null, false, 0])
  }
  // Three slots with one not quiet: the rows, not the countdown.
  for (const [timerState, ringState] of [['active', 'off'], ['idle', 'on'], ['unavailable', 'off'], ['idle', 'unknown']]) {
    const card = timerCard([...pair(1, 'idle', 'off'), ...pair(2, timerState, ringState), ...pair(3, 'idle', 'off')], ready, at)
    assert.deepEqual([card?.stand, card?.board.rows.length], [null, 1], `${timerState}/${ringState}`)
  }
  // The clock decides nothing about quiet.
  assert.ok(timerCard(allQuiet(), ready, 0)?.stand)
  assert.equal(useTimerBoard(allQuiet()), true)
  assert.equal(useTimerBoard(pair(1, 'idle', 'off')), true)
})

test('the Timers card keeps its slot, names itself for what it shows and opens that detail', () => {
  const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
  const labels = Object.fromEntries([...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].map(({ id, label }) => [id, label]))
  assert.deepEqual([labels.countdown, labels.timers], [undefined, 'Timers'])
  assert.ok(EVERYDAY_LAYOUT.fixed.some(({ id }) => id === 'timers'))
  // The hook, the slot, the place and the arrangement are those of the group, whatever the card shows.
  assert.match(card, /data-slot=\{slotId\}\s+data-testid="group-\{group\}"\s+data-arr=\{mode\}\s+data-count=\{entries\.length\}/)
  assert.match(card, /const place = \$derived\(\$slotOrder\.indexOf\(group\)\)/)
  assert.match(card, /if \(\$arrange\.on\) pickGroup\(group\)/)
  // Weather draws its condition, and an open door or lock its own icon. The shared slot follows its Timers or Countdown face.
  assert.match(card, /const badge = \$derived\(group === 'weather'\s+\? weatherIcon\([^\n]+\)\s+: doors\.some\([^\n]+\) \? 'garage-open'\s+: group === 'locks' && [^\n]+LOCK_ICONS\[[^\n]+\] \?\? face : face\)/)
  assert.match(card, /\{#if badge\}<span class="badge tint" class:warn=\{[^}]+\}><Icon name=\{badge\} \/><\/span>\{\/if\}/)
  // The board is read once. The heading and the tap follow the same reading as the rows.
  assert.equal(card.match(/timerCard\(/g)?.length, 1)
  assert.equal(/useTimerBoard|timerBoard\(/.test(card), false)
  assert.match(card, /const timers = \$derived\(group === 'timers' \? timerCard\(entries, \$view\.byGroup\.countdown \?\? \[\], \$now\) : null\)/)
  assert.match(card, /const face = \$derived\(timers\?\.stand \|\| onlyCountdown \? 'countdown' : group\)/)
  assert.match(card, /face === 'countdown' \? 'Countdown'/)
  assert.match(card, /find\(\(slot\) => slot\.id === face\)\?\.label \?\? face/)
  assert.match(card, /<span class="title grow ell">\{title\}<\/span>/)
  // A tap opens the detail of what it shows. Only Board also offers a hold for more information.
  assert.match(card, /if \(\$arrange\.on\) pickGroup\(group\)\n\s+else open\(event\.target, face\)\n/)
  assert.match(card, /function open\(target: unknown, group: string\): void \{\n[^\n]*\n\s+if \(group === .lunch. [^\n]+ return\n\s+if \(entries\.length > 0\) detail\.set\(\{ title: label, group \}\)\n\s+\}/)
  assert.equal(card.match(/\bopen\(/g)?.length, 2)
  assert.equal(card.match(/detail\.set\(/g)?.length, 2)
  assert.match(card, /if \(group !== 'board'[^\n]+ return\s+event\.preventDefault\(\)\s+if \(!\$detail && !\$themeOpen\) detail\.set\(\{ title: label, group, boardInfo: true \}\)/)
  assert.match(card, /\{#if timers\}\s+<TimerGlance card=\{timers\} \/>/)
  // The other groups' branches are as they were.
  assert.ok(card.includes('<CalendarGlance {agenda} {visible} fitted={rows => visible = rows} />'))
  for (const hook of ['notice-glance', 'movie-glance', 'entry-{row.entry.key}']) {
    assert.ok(card.includes(`data-testid="${hook}"`), hook)
  }

  const glance = readFileSync(new URL('../src/views/TimerGlance.svelte', import.meta.url), 'utf8')
  // While arranging, a countdown is one line of its own summary.
  assert.match(glance, /data-testid="timer-countdown-\{entry\.key\}">\{describe\(entry, \$now\)\.value\}</)
  assert.match(glance, /data-testid="timer-glance" data-rows=\{board\.rows\.length\}/)
  assert.match(glance, /\{:else if plan\}/)
  assert.equal(/timerBoard|countdownFallback/.test(glance), false)
  // Nothing is said to be off unless the board is quiet.
  assert.match(glance, /\{board\.quiet \? 'No timers running' : `\$\{board\.slots\.length\} of 3 timers reported`\}/)
  assert.equal(glance.match(/No timers running/g)?.length, 1)
  const detail = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
  assert.match(detail, /data-testid="switch-time"/)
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

test('the card part is spans only, and neither part sets a style, schedules or sends anything by itself', () => {
  const glance = elements('TimerGlance.svelte')
  assert.ok(glance.names.length > 0)
  assert.deepEqual([...new Set(glance.names)], ['span'])
  const detail = elements('TimerDetail.svelte')
  const factCard = elements('FactCard.svelte')
  const facts = elements('Facts.svelte')
  const allowed = new Set(['div', 'section', 'article', 'h2', 'p', 'span', 'dl', 'dt', 'dd'])
  // The detail alone has buttons: the four timer ones and the sound. Each handler is a tap, and nothing else.
  assert.equal(detail.names.filter((name) => name === 'button').length, 4)
  assert.deepEqual([...detail.source.matchAll(/\bon\w+=\{([^}]*)\}/g)].map((match) => match[1]), [
    'act.stop', 'act.add', 'act.cancel', 'chime.tap',
  ])
  assert.deepEqual(detail.attributes.filter((name) => /^on\w+$/.test(name)), Array(4).fill('onclick'))
  detail.names = detail.names.filter((name) => name !== 'button')
  // Only the bar's length is a style, and it is drawn without layout.
  assert.deepEqual([...detail.source.matchAll(/style:[^=]+="[^"]+"/g)].map(([style]) => style), ['style:transform="scaleX({slot.share})"'])
  detail.attributes = detail.attributes.filter((name) => name !== 'onclick' && name !== 'transform')
  assert.match(detail.source, /epoch: timerEpoch\(\), current: timerEpoch/)
  assert.match(detail.source, /data-testid="timer-view-only">View only\. Timer buttons are not available here\.</)
  // Only control displays load chime code on a ringing transition.
  assert.ok(glance.source.includes("if (import.meta.env.VITE_PANEL_CONTROLS === '1' && ringing) {"))
  assert.ok(glance.source.includes("void import('../core/timer-chime.ts').then(chime => chime.pageChime({ session, storage, view })"))
  assert.equal(glance.source.match(/timer-chime/g)?.length, 1)
  assert.ok(glance.source.includes("import { now, session, storage, view } from '../shell/runtime.ts'"))
  assert.doesNotMatch(glance.source, /from '\.\.\/core\/timer-(?:chime|actions)/)
  assert.match(detail.source, /data-testid="timer-detail"/)
  assert.match(detail.source, /data-testid="detail-\{slot\.timer\.key\}"/)
  assert.match(detail.source, /data-testid="detail-\{slot\.ring\.key\}"/)
  assert.equal(detail.source.match(/data-testid="detail-\{/g)?.length, 2)
  assertFactCard(detail.source, /\{#each board\.others as entry \(entry\.key\)\}\s*<FactCard \{entry\} \{now\} look="read" \/>/)
  assert.ok(detail.names.filter((name) => name === 'h2').length >= 2)
  for (const { names } of [detail, factCard, facts]) {
    assert.deepEqual(names.filter((name) => !allowed.has(name)), [])
  }
  for (const { attributes, source } of [glance, detail, factCard, facts]) {
    assert.equal(attributes.some((name) => /^(?:style|on\w+)$/.test(name)), false)
    assert.equal(/setTimeout|setInterval|requestAnimationFrame|fetch\(|WebSocket|\.send\(|callService|url\(|@keyframes|animation|transition/.test(source), false)
    assert.equal(/\.key\.|\.key\[|split\(|match\(|RegExp|startsWith|endsWith/.test(source), false)
  }
})
