import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import type { KeyRow } from '../src/core/device-keys.ts'
import { restingPlayer } from '../src/core/music-rest.ts'
import { musicSheet, playerEntry, type Player, type Sheet } from '../src/core/music-sheet.ts'
import { nowPlaying } from '../src/core/now-playing.ts'

const first: Player = {
  id: 'item_' + 'a'.repeat(24), home: 'item_' + 'b'.repeat(24), label: 'Speaker A',
  state: 'playing', revision: '1'.repeat(32), percent: 25, muted: false,
  title: 'Test track', artist: 'Test artist', actions: ['pause', 'next', 'previous', 'volume', 'mute', 'off'],
}
const second: Player = {
  ...first, id: 'item_' + 'c'.repeat(24), home: 'item_' + 'd'.repeat(24), label: 'Speaker B',
  state: 'off', revision: '2'.repeat(32), percent: null, muted: null, actions: ['on'],
}
function view(sheet: ReturnType<typeof musicSheet>) {
  let value!: Sheet
  sheet.subscribe(current => value = current)()
  return value
}

beforeEach(() => mock.timers.enable({ apis: ['setTimeout'] }))
afterEach(() => mock.timers.reset())

async function settled() {
  for (let i = 0; i < 40; i++) await Promise.resolve()
}

function setup(key = first.home) {
  const calls: Record<string, unknown>[] = []
  const input = {
    launcher: undefined as unknown, epoch: 7 as number | undefined, time: 1000, players: [first, second],
    readError: '', slow: 0, writeErrors: [] as string[], result: { sent: true } as unknown,
    /** What the speaker does with an accepted request. */
    obey: () => {},
  }
  const sheet = musicSheet(key, () => input.epoch, async (name, epoch, body) => {
    assert.equal(name, 'music')
    assert.equal(epoch, input.epoch)
    calls.push(body)
    if (body.op === 'read') {
      if (input.slow) await new Promise(resolve => setTimeout(resolve, input.slow))
      if (input.readError) throw new Error(input.readError)
      return { players: structuredClone(input.players), launcher: input.launcher }
    }
    const error = input.writeErrors.shift()
    if (error !== undefined) throw new Error(error)
    input.obey()
    return input.result
  }, 'https://panel.test', () => input.time)
  async function pass(ms: number) {
    for (let left = ms; left > 0; left -= 1000) {
      input.time += Math.min(left, 1000)
      mock.timers.tick(Math.min(left, 1000))
      await settled()
    }
  }
  const change = (patch: Partial<Player>) => {
    input.players[0] = { ...input.players[0], ...patch, revision: Math.random().toString(16).slice(2).padEnd(32, '0') }
  }
  return { input, calls, sheet, pass, change, writes: () => calls.filter(call => call.op !== 'read') }
}

test('without an admission nothing is read or sent', async () => {
  const { sheet, input, calls } = setup(first.id)
  input.epoch = undefined
  sheet.sync()
  await sheet.read()
  sheet.select(first.id)
  await sheet.act(first, 'next')
  assert.deepEqual(calls, [])
  assert.equal(view(sheet).current, undefined)
})

test('an answer that is none or an unrecognized opener ends the controls, never defaults to the first player', async () => {
  for (const [scenario, players] of Object.entries({
    missing: [first, second], 'no list': undefined, 'an empty row': [first, null], 'not a speaker': [first, { id: second.id }],
  })) {
    const { sheet, input, calls } = setup(scenario === 'missing' ? 'unknown' : first.id)
    input.players = players as Player[]
    await sheet.read()
    input.players = [first, second]
    await sheet.read()
    assert.equal(view(sheet).current, undefined, scenario)
    assert.deepEqual(calls, [{ op: 'read' }])
  }
})

test('a failed read keeps the last speaker and is asked again on its own', async () => {
  const { sheet, input, pass, calls } = setup()
  input.readError = 'unavailable'
  await sheet.read()
  assert.equal(view(sheet).note, 'Controls unavailable')
  input.readError = ''
  await pass(5000)
  assert.equal(view(sheet).current?.id, first.id)
  assert.equal(view(sheet).note, '')
  const { current } = view(sheet)
  for (const error of ['busy', 'unavailable', 'unconfirmed']) {
    input.readError = error
    await sheet.read()
    assert.equal(view(sheet).current, current, error)
    assert.equal(view(sheet).note, '')
  }
  assert.equal(calls.length, 5)
})

test('both Home and room keys match exactly, and change of selection sends nothing', async () => {
  const room = setup(second.id)
  await room.sheet.read()
  assert.equal(view(room.sheet).current?.id, second.id)
  const { sheet, writes } = setup()
  await sheet.read()
  const start = view(sheet).current!
  assert.equal(start.id, first.id)
  assert.equal(nowPlaying(playerEntry(start)).volume, '25%')
  sheet.select('unrecognized')
  assert.equal(view(sheet).current, start)
  sheet.select(second.id)
  const next = view(sheet).current!
  assert.equal(next.label, second.label)
  assert.equal(nowPlaying(playerEntry(next)).title, '')
  await sheet.act(start, 'next')
  await sheet.act(next, 'off')
  assert.deepEqual(writes(), [])
  await sheet.act(next, 'on')
  assert.deepEqual(writes(), [{ op: 'on', player: second.id, revision: second.revision }])
})

test('a dropped selection or opening binding cancels outstanding actions', async () => {
  for (const remaining of [first, second]) {
    const { sheet, input, writes } = setup()
    await sheet.read()
    sheet.select(second.id)
    const player = view(sheet).current!
    input.players = [remaining]
    await sheet.read()
    assert.equal(view(sheet).current, undefined)
    await sheet.act(player, 'on')
    assert.deepEqual(writes(), [])
  }
})

test('a stale handle cannot act across a revised reading, selection cycle or reconnect', async () => {
  const { sheet, input, writes } = setup()
  await sheet.read()
  const start = view(sheet).current!
  await sheet.read()
  assert.equal(view(sheet).current, start, 'an unchanged poll does not interrupt a press')
  sheet.select(second.id)
  sheet.select(first.id)
  await sheet.act(start, 'next')
  const again = view(sheet).current!
  input.players[0] = { ...first, revision: 'e'.repeat(32), actions: ['pause'] }
  await sheet.read()
  await sheet.act(again, 'pause')
  await sheet.act(view(sheet).current!, 'next')
  const before = view(sheet).current!
  input.epoch = 8
  await sheet.act(before, 'pause')
  assert.deepEqual(writes(), [])
  await settled()
  assert.notEqual(view(sheet).current, before, 'a new session needs a new press')
})

test('a press shows at once, and only the speaker itself confirms it', async () => {
  const { sheet, input, pass, change, writes } = setup()
  await sheet.read()
  for (const percent of [undefined, 25, NaN, Infinity, 0.1, -1, 101]) await sheet.act(view(sheet).current!, 'volume', percent)
  assert.deepEqual(writes(), [])
  const sending = sheet.act(view(sheet).current!, 'volume', 29)
  assert.deepEqual([view(sheet).pending, view(sheet).wanted, view(sheet).sending], ['volume', 29, true])
  assert.equal(view(sheet).current?.percent, 25, 'the reading itself is never changed')
  await sheet.act(view(sheet).current!, 'previous')
  sheet.select(second.id)
  await sending
  assert.deepEqual([view(sheet).pending, view(sheet).wanted, view(sheet).sending], ['volume', 29, false])
  assert.equal(view(sheet).current?.id, first.id)
  change({ percent: 29 })
  await pass(1000)
  assert.deepEqual([view(sheet).pending, view(sheet).wanted, view(sheet).current?.percent, view(sheet).note], [undefined, undefined, 29, ''])
  assert.deepEqual(writes(), [{ op: 'volume', player: first.id, revision: first.revision, percent: 29 }])
  void input
})

const source = (now: string) => ({ op: 'key_source', name: 'Source', now, all: [['TV', 'TV', { with: { at: 0, mark: 7 } }], ['Line-in', 'Line-in', { with: { at: 1, mark: 9 } }]] }) as KeyRow
const shuffle = (on: boolean) => ({ all: [['key_shuffle', 'Shuffle', { on, with: { on: !on } }]] }) as KeyRow
const line = { op: 'key_source', value: 'Line-in', args: { at: 1, mark: 9 } }
const mix = { op: 'key_shuffle', value: 'key_shuffle', args: { on: true } }
const group = (on: boolean) => ({ op: 'key_group', name: 'Group', now: null, all: [['a1', 'Study', { on, with: { at: 1, on: !on } }], ['b2', 'Porch', { on: true, with: { at: 2, on: false } }]] }) as KeyRow
const joins = { op: 'key_group', value: 'a1', args: { at: 1, on: true } }

test('a source or shuffle goes out with its own arguments, and is done when its row shows it', async () => {
  for (const [choice, done] of [
    [line, [shuffle(false), source('Line-in'), group(false)]], [mix, [shuffle(true), source('TV'), group(false)]], [joins, [shuffle(false), source('TV'), group(true)]],
  ] as const) {
    const { sheet, change, pass, writes, input } = setup()
    input.players[0] = { ...first, keys: [shuffle(false), source('TV'), group(false)] }
    await sheet.read()
    await sheet.act(view(sheet).current!, 'key', undefined, undefined, choice)
    assert.deepEqual(writes(), [{ op: choice.op, player: first.id, revision: first.revision, args: choice.args }])
    assert.deepEqual([view(sheet).pending, view(sheet).choice], ['key', choice])
    // Another change, a speaker that has no rows any more and one whose key is gone prove nothing.
    change({ percent: 60 })
    await pass(1000)
    assert.equal(view(sheet).pending, 'key')
    for (const keys of [undefined, [{ ...group(true), all: group(true).all.slice(1) }], [{ ...group(true), op: 'key_other' }], [{ ...source(choice.value), op: 'key_other' }]]) {
      change({ keys })
      await pass(1000)
      assert.equal(view(sheet).pending, 'key')
    }
    change({ keys: done as unknown as KeyRow[] })
    await pass(1000)
    assert.deepEqual([view(sheet).pending, view(sheet).choice, view(sheet).note], [undefined, undefined, ''])
    assert.equal(writes().length, 1)
  }
})

test('a speaker that leaves the group and the list with it is out', async () => {
  const { sheet, change, pass, input } = setup()
  const others = { op: 'key_group', name: 'Group', now: null, all: [['a1', 'Study', { on: false, with: { at: 1, on: true } }], ['others', 'Others', { on: true, with: { at: 10, on: false } }]] } as unknown as KeyRow
  input.players[0] = { ...first, keys: [others] }
  await sheet.read()
  await sheet.act(view(sheet).current!, 'key', undefined, undefined, { op: 'key_group', value: 'others', args: { at: 10, on: false } })
  change({ percent: 60 })
  await pass(1000)
  assert.equal(view(sheet).pending, 'key')
  change({ keys: [{ ...others, all: others.all.slice(0, 1) }] })
  await pass(1000)
  assert.deepEqual([view(sheet).pending, view(sheet).note], [undefined, ''])
})

test('a key of a speaker does what it said when it was pressed, or nothing', async () => {
  const row = (says?: string, on = false) => ({ ...group(on), all: [['a1', 'Study', { on, with: { at: 1, on: !on }, ...(says && { says }) }]] }) as KeyRow
  const setting = async (keys: KeyRow[]) => {
    const all = setup()
    all.input.players[0] = { ...first, keys }
    await all.sheet.read()
    return { ...all, press: (says?: string) => all.sheet.act(view(all.sheet).current!, 'key', undefined, undefined, { ...joins, says }) }
  }
  // Refused, because Study began to play. A second try would stop its music, and the key did not say so.
  const late = await setting([row()])
  late.input.writeErrors = ['conflict']
  late.change({ keys: [row('Stops its own music')] })
  await late.press()
  assert.deepEqual([late.writes().length, view(late.sheet).pending, view(late.sheet).note], [1, undefined, 'Player changed · try again'])
  await late.press('Stops its own music')
  assert.equal(late.writes().length, 2)
  // Its line changed while a finger was on it: nothing goes out.
  const held = await setting([row('Stops its own music')])
  await held.press()
  assert.deepEqual([held.writes(), view(held.sheet).note], [[], 'Player changed · try again'])
  // Another track is no other promise: refused once, it goes out again.
  const same = await setting([row('Stops its own music')])
  same.input.writeErrors = ['conflict']
  same.change({ title: 'Another track' })
  await same.press('Stops its own music')
  assert.deepEqual([same.writes().length, view(same.sheet).pending], [2, 'key'])
  // The speaker does not offer it any more: another row, another name for the same call, or a source that moved in its list.
  const [, label, more] = row().all[0]
  for (const keys of [undefined, [source('TV')], [{ ...row(), op: 'key_other' }],
    [{ ...row(), all: [['c3', label, more]] }]]) {
    const gone = await setting(keys as KeyRow[])
    await gone.press()
    assert.deepEqual([gone.writes(), view(gone.sheet).note], [[], 'Player changed · try again'], JSON.stringify(keys))
  }
  const moved = await setting([source('TV')])
  await moved.sheet.act(view(moved.sheet).current!, 'key', undefined, undefined, { ...line, args: { at: 2, mark: 9 } })
  assert.deepEqual([moved.writes(), view(moved.sheet).note], [[], 'Player changed · try again'])
})

test('the source it already has sends nothing, and one that never comes says so', async () => {
  const { sheet, pass, writes, input } = setup()
  input.players[0] = { ...first, keys: [source('Line-in')] }
  await sheet.read()
  await sheet.act(view(sheet).current!, 'key', undefined, undefined, line)
  assert.deepEqual([writes(), view(sheet).pending], [[], undefined])
  await sheet.act(view(sheet).current!, 'key', undefined, undefined, { op: 'key_source', value: 'TV', args: { at: 0, mark: 7 } })
  await pass(7000)
  assert.deepEqual([view(sheet).pending, view(sheet).note, writes().length], [undefined, 'No confirmation', 1])
  input.writeErrors = ['conflict', 'rejected']
  await sheet.act(view(sheet).current!, 'key', undefined, undefined, { op: 'key_source', value: 'TV', args: { at: 0, mark: 7 } })
  assert.deepEqual([view(sheet).note, writes().length], ['Player changed · try again', 3], 'the list changed under the finger')
})

test('a speaker that stays out of the group is named', async () => {
  const { sheet, pass, writes, input } = setup()
  input.players[0] = { ...first, keys: [group(false)] }
  await sheet.read()
  await sheet.act(view(sheet).current!, 'key', undefined, undefined, { ...joins, miss: 'Study did not join' })
  await pass(5000)
  assert.equal(view(sheet).pending, 'key')
  await pass(2000)
  assert.deepEqual([view(sheet).pending, view(sheet).note, writes().length], [undefined, 'Study did not join', 1])
})

test('a key tapped twice is sent once, and can be tried again when nothing came of it', async () => {
  const { sheet, pass, writes, input } = setup()
  const study = group(false)
  input.players[0] = { ...first, keys: [study, { op: 'key_group', now: null, all: [['x', 'Den', { with: { at: 5, on: true }, on: false }]] }] }
  await sheet.read()
  const tap = async (row = study) => {
    const [value, , more] = row.all[0]
    void sheet.choose(view(sheet).current!, row, value, more)
    await settled()
  }
  await tap()
  assert.equal(view(sheet).sending, false, 'the gateway has it, the speaker has not said so')
  await tap()
  assert.deepEqual([writes().length, view(sheet).pending], [1, 'key'])
  await tap(view(sheet).current!.keys![1])
  assert.equal(writes().length, 2, 'another speaker is another request')
  await pass(7000)
  assert.equal(view(sheet).pending, undefined)
  await tap()
  assert.equal(writes().length, 3)
})

const at = (seconds: number) => ({ track: { at: seconds, of: 245, set: true as const } })

test('a track is moved once, in whole seconds, and is there when the speaker plays from there', async () => {
  for (const wanted of [200, 5, 66, 56, 61]) {
    const { sheet, pass, writes, input } = setup()
    // Time alone is no new reading: the revision stays, and the bar gets the newer place all the same.
    input.players[0] = { ...first, ...at(40) }
    await sheet.read()
    const { current } = view(sheet)
    input.players[0] = { ...first, ...at(61) }
    await sheet.read()
    assert.equal(view(sheet).current, current)
    assert.equal(view(sheet).current!.track!.at, 61)
    void sheet.seek(current!, wanted)
    assert.deepEqual([view(sheet).pending, view(sheet).wanted], ['seek', wanted])
    await settled()
    assert.deepEqual(writes(), [{ op: 'seek', player: first.id, seconds: wanted, revision: first.revision }])
    // Still playing where it was: that is no confirmation, also not close by.
    input.players[0] = { ...first, ...at(62) }
    await pass(1000)
    assert.equal(view(sheet).pending, wanted === 61 ? undefined : 'seek', String(wanted))
    input.players[0] = { ...first, ...at(wanted + 2) }
    await pass(1000)
    assert.deepEqual([view(sheet).pending, view(sheet).note, writes().length], [undefined, '', 1])
  }
})

test('a move that never comes says so, and one to the end is done with the next track, or with none', async () => {
  const send = async (state = 'playing') => {
    const all = setup()
    all.input.players[0] = { ...first, state, ...at(61) }
    await all.sheet.read()
    all.sheet.seek(view(all.sheet).current!, 245)
    await settled()
    return all
  }
  const still = await send('paused')
  await still.pass(7000)
  assert.deepEqual([view(still.sheet).pending, view(still.sheet).note], [undefined, 'No confirmation'])
  for (const patch of [{ title: 'Another track', ...at(1) }, { state: 'idle', track: undefined }]) {
    const next = await send()
    next.change(patch)
    await next.pass(1000)
    assert.deepEqual([view(next.sheet).pending, view(next.sheet).note], [undefined, ''])
  }
})

test('a short move is told from a track that has only played on, also after some seconds', async () => {
  const send = async (state: string) => {
    const all = setup()
    all.input.players[0] = { ...first, state, ...at(61) }
    await all.sheet.read()
    all.sheet.seek(view(all.sheet).current!, 70)
    await settled()
    return all
  }
  // Five seconds on it is at 66 by itself, which is nearer to 70 than to where it was.
  const playing = await send('playing')
  playing.input.players[0] = { ...first, ...at(66) }
  await playing.pass(5000)
  assert.equal(view(playing.sheet).pending, 'seek')
  await playing.pass(2000)
  assert.equal(view(playing.sheet).note, 'No confirmation')
  // A paused one does not run on. Where it stands is where it was put.
  const paused = await send('paused')
  await paused.pass(4500)
  assert.equal(view(paused.sheet).pending, 'seek')
  paused.input.players[0] = { ...first, state: 'paused', ...at(70) }
  await paused.pass(1000)
  assert.deepEqual([view(paused.sheet).pending, view(paused.sheet).note], [undefined, ''])
})

test('a slide belongs to the song it began in, and one that was cut off says so', async () => {
  for (const patch of [{ title: 'Another track' }, { artist: 'Another artist' }, { percent: 60 }]) {
    const { sheet, change, writes, input } = setup()
    input.players[0] = { ...first, ...at(61) }
    await sheet.read()
    const begun = view(sheet).current!
    change(patch)
    await sheet.read()
    assert.notEqual(view(sheet).current, begun)
    sheet.seek(begun, 200)
    await settled()
    // Another level is still the same song.
    if ('percent' in patch) assert.equal(writes().length, 1)
    else assert.deepEqual([writes(), view(sheet).pending, view(sheet).note], [[], undefined, 'Player changed · try again'])
  }
  // Refused, because another song had just begun.
  const late = setup()
  late.input.players[0] = { ...first, ...at(61) }
  await late.sheet.read()
  const begun = view(late.sheet).current!
  late.input.writeErrors = ['conflict']
  late.change({ title: 'Another track' })
  late.sheet.seek(begun, 200)
  await settled()
  assert.deepEqual([late.writes().length, view(late.sheet).note], [1, 'Player changed · try again'])
  late.sheet.seek(begun)
  assert.deepEqual([late.writes().length, view(late.sheet).note], [1, 'Not sent · try again'])
  // It loads by now, and the gateway refuses.
  const loads = setup()
  loads.input.players[0] = { ...first, ...at(61) }
  await loads.sheet.read()
  loads.input.writeErrors = ['rejected']
  loads.sheet.seek(view(loads.sheet).current!, 200)
  await settled()
  assert.deepEqual([loads.writes().length, view(loads.sheet).note], [1, 'Not possible now'])
  // The connection went while the finger was on it.
  loads.input.epoch = undefined
  loads.sheet.sync()
  loads.sheet.seek(view(loads.sheet).current!, 100)
  assert.deepEqual([loads.writes().length, view(loads.sheet).note], [1, 'Not sent · try again'])
  // Another speaker was chosen while the finger was on it.
  late.sheet.select(second.id)
  late.sheet.seek(begun, 200)
  await settled()
  assert.equal(late.writes().length, 1)
})

test('an accepted request that changes nothing says so, then lets the artist back', async () => {
  for (const [op, note] of [['mute', 'No confirmation'], ['next', 'Sent · no change yet'], ['previous', 'Sent · no change yet']] as const) {
    const { sheet, pass, writes } = setup()
    await sheet.read()
    await sheet.act(view(sheet).current!, op)
    await pass(5000)
    assert.equal(view(sheet).pending, op)
    await pass(2000)
    assert.deepEqual([view(sheet).pending, view(sheet).note, view(sheet).current?.muted], [undefined, note, false])
    await pass(8000)
    assert.equal(view(sheet).note, '')
    assert.equal(writes().length, 1, 'waiting only reads')
  }
})

test('each operation is confirmed by its own reading', async () => {
  const cases: [Player['actions'][number], Partial<Player>, Partial<Player>][] = [
    ['pause', { title: 'Another track' }, { state: 'paused', actions: ['play', 'volume'] }],
    ['mute', { percent: 80 }, { muted: true, actions: ['pause', 'unmute'] }],
    ['next', {}, { title: 'Another track' }],
    ['volume', { percent: 26 }, { percent: 60 }],
  ]
  for (const [op, other, done] of cases) {
    const { sheet, pass, change } = setup()
    await sheet.read()
    await sheet.act(view(sheet).current!, op, op === 'volume' ? 60 : undefined)
    if (Object.keys(other).length) change(other)
    await pass(1000)
    assert.equal(view(sheet).pending, op, op + ' is not confirmed by an unrelated change')
    change(done)
    await pass(1000)
    assert.equal(view(sheet).pending, undefined, op)
    assert.equal(view(sheet).note, '')
  }
})

test('a second press can follow as soon as the gateway has the first', async () => {
  const { sheet, writes } = setup()
  await sheet.read()
  await sheet.act(view(sheet).current!, 'next')
  await sheet.act(view(sheet).current!, 'next')
  await sheet.act(view(sheet).current!, 'volume', 40)
  assert.deepEqual(writes().map(call => call.op), ['next', 'next', 'volume'])
})

test('a busy endpoint or a moved reading is tried once more, a skip only when it never arrived', async () => {
  for (const [op, error, sent] of [['volume', 'busy', 2], ['volume', 'conflict', 2], ['mute', 'conflict', 2], ['next', 'busy', 2], ['next', 'conflict', 1]] as const) {
    const { sheet, input, pass, change, writes } = setup()
    await sheet.read()
    input.writeErrors = [error]
    if (error === 'conflict') change({ title: 'Another track' })
    void sheet.act(view(sheet).current!, op, op === 'volume' ? 40 : undefined)
    await settled()
    await pass(1000)
    assert.equal(writes().length, sent, `${op} after ${error}`)
    if (sent === 2 && op !== 'next') assert.equal(writes()[1].revision, input.players[0].revision)
    if (sent === 1) assert.equal(view(sheet).note, 'Player changed · try again')
  }
})

test('a level set by someone else while waiting is not sent again', async () => {
  const { sheet, input, change, writes } = setup()
  await sheet.read()
  input.writeErrors = ['conflict']
  change({ percent: 40 })
  await sheet.act(view(sheet).current!, 'volume', 40)
  assert.equal(writes().length, 1)
  assert.deepEqual([view(sheet).pending, view(sheet).note], [undefined, ''])
})

test('the chosen speaker tapped again keeps what it was asked for, and still ends a question', async () => {
  const { sheet, change, pass, writes } = setup()
  await sheet.read()
  await sheet.act(view(sheet).current!, 'volume', 29)
  const waiting = view(sheet).current!
  sheet.select(first.id)
  sheet.select(first.id)
  assert.deepEqual([view(sheet).pending, view(sheet).wanted], ['volume', 29], 'the slider does not jump back')
  await sheet.act(waiting, 'next')
  await sheet.act(view(sheet).current!, 'off')
  assert.equal(view(sheet).confirming, true)
  sheet.select(first.id)
  assert.deepEqual([view(sheet).confirming, view(sheet).pending], [false, 'volume'])
  change({ percent: 29 })
  await pass(1000)
  assert.deepEqual([view(sheet).pending, view(sheet).wanted, view(sheet).note], [undefined, undefined, ''], 'the report still ends the wait')
  await sheet.act(view(sheet).current!, 'volume', 40)
  sheet.select(second.id)
  assert.deepEqual([view(sheet).current?.id, view(sheet).pending, view(sheet).wanted], [second.id, undefined, undefined], 'another speaker was asked for nothing')
  assert.equal(writes().length, 2)
})

test('confirmation is limited to the same player and revision within ten seconds', async () => {
  const { sheet, input, writes } = setup()
  await sheet.read()
  const start = view(sheet).current!
  await sheet.act(start, 'off')
  assert.equal(view(sheet).confirming, true)
  await sheet.act(start, 'next')
  assert.deepEqual(writes(), [])
  input.time += 10000
  await sheet.act(start, 'off')
  assert.deepEqual(writes(), [])
  sheet.select(first.id)
  assert.equal(view(sheet).confirming, false)
  await sheet.act(view(sheet).current!, 'off')
  input.players[0] = { ...first, revision: 'a'.repeat(32) }
  await sheet.read()
  assert.equal(view(sheet).confirming, false)
  const next = view(sheet).current!
  await sheet.act(next, 'off')
  assert.deepEqual(writes(), [])
  await sheet.act(next, 'off')
  assert.deepEqual(writes(), [{ op: 'off', player: first.id, revision: next.revision, confirm: true }])
})

test('a refusal says what happened without forwarding an error or changing the reading', async () => {
  for (const [failure, note] of [['rejected', 'Change refused'], ['internal data', 'No confirmation'], ['', 'No confirmation']]) {
    const { sheet, input, writes } = setup()
    if (failure) input.writeErrors = [failure]
    else input.result = { sent: false }
    await sheet.read()
    await sheet.act(view(sheet).current!, 'mute')
    assert.equal(view(sheet).current?.muted, false)
    assert.equal(view(sheet).pending, undefined)
    assert.equal(view(sheet).note, note)
    assert.deepEqual(writes(), [{ op: 'mute', player: first.id, revision: first.revision }])
  }
})

test('late reads and writes cannot repopulate a dismissed sheet or cross into the next session', async () => {
  const opening = setup()
  const pending = opening.sheet.read()
  opening.sheet.close()
  await pending
  assert.equal(view(opening.sheet).current, undefined)
  const { sheet, calls } = setup()
  await sheet.read()
  const sending = sheet.act(view(sheet).current!, 'next')
  await Promise.resolve()
  assert.equal(calls.length, 2, 'the request is on its way')
  sheet.close()
  await sending
  assert.equal(view(sheet).current, undefined)
  assert.equal(calls.length, 2)
  const next = setup()
  await next.sheet.read()
  const late = next.sheet.act(view(next.sheet).current!, 'volume', 40)
  await Promise.resolve()
  next.input.epoch = 8
  next.sheet.sync()
  await late
  await settled()
  assert.deepEqual([view(next.sheet).pending, view(next.sheet).wanted, view(next.sheet).note], [undefined, undefined, ''])
})

test('a covered card keeps its readings, drops its press, and reads again when uncovered', async () => {
  const { sheet, input, change, calls } = setup()
  await sheet.read()
  await sheet.act(view(sheet).current!, 'off')
  input.epoch = undefined
  sheet.sync()
  assert.deepEqual([view(sheet).confirming, view(sheet).current?.id], [false, first.id])
  const sent = calls.length
  await sheet.read()
  assert.equal(calls.length, sent)
  change({ percent: 70 })
  input.epoch = 7
  sheet.sync()
  await settled()
  assert.equal(view(sheet).current?.percent, 70)
})

test('a change during a read is read again', async () => {
  const { sheet, change, calls } = setup()
  const reading = sheet.read()
  change({ percent: 70 })
  void sheet.read()
  await reading
  await settled()
  assert.equal(calls.length, 2)
  assert.equal(view(sheet).current?.percent, 70)
})

test('a grant change cancels confirmation even if the reading revision is reused', async () => {
  const { sheet, input, writes } = setup()
  await sheet.read()
  const start = view(sheet).current!
  await sheet.act(start, 'off')
  input.players[0] = { ...first, actions: ['pause'] }
  await sheet.read()
  assert.equal(view(sheet).confirming, false)
  await sheet.act(start, 'off')
  await sheet.act(view(sheet).current!, 'off')
  assert.deepEqual(writes(), [])
})

test('only a separate canonical HTTPS root on a live music read offers Music Assistant', async () => {
  const { sheet, input } = setup()
  input.players[0] = { ...first, title: 'https://track.test/' }
  for (const raw of [undefined, null, {}, ['https://music.test/'], 'javascript:alert(1)', 'http://music.test/',
    'https://panel.test/', 'https://music.test', '//music.test/', 'https://user@music.test/',
    'https://music.test:443/', 'https://music.test/?q', 'https://music.test/#', 'https://music.test/library',
    'https://music.test/../', 'https://music.test/\n', 'https://127.0.0.1/', 'https://music..test/',
    'https://' + 'x'.repeat(64) + '.test/']) {
    input.launcher = raw
    await sheet.read()
    assert.equal(view(sheet).launcher, undefined, String(raw))
    assert.equal(view(sheet).current?.id, first.id)
  }
  input.launcher = 'https://music.test/'
  await sheet.read()
  assert.equal(view(sheet).launcher, input.launcher)
})

test('the launch stays offered while idle, unavailable or briefly unreadable, and goes when it is withdrawn', async () => {
  const { sheet, input, change } = setup()
  input.launcher = 'https://music.test/'
  for (const state of ['idle', 'unavailable']) {
    change({ state, actions: [], percent: null })
    await sheet.read()
    assert.equal(view(sheet).launcher, input.launcher, state)
  }
  input.readError = 'busy'
  await sheet.read()
  assert.equal(view(sheet).launcher, input.launcher)
  input.readError = ''
  input.launcher = undefined
  await sheet.read()
  assert.equal(view(sheet).launcher, undefined)
})

const resting = (patch: Partial<Parameters<typeof restingPlayer>[0]>, acts = true) => restingPlayer({
  key: first.home, label: 'Speaker A', group: 'music', kind: 'media_player', state: 'playing', attributes: { volume_level: 0.58 }, ...patch,
}, acts)

test('before the first touch the card draws what Home knows, and offers nothing without a grant', () => {
  const player = resting({ state: 'idle', muted: true }, false)
  assert.deepEqual([player.percent, player.muted, player.actions, player.state], [58, true, [], 'idle'])
  const offers = (patch: Parameters<typeof resting>[0]) => [...resting(patch).actions].sort().join()
  assert.equal(offers({}), 'mute,next,pause,previous,volume')
  assert.equal(offers({ state: 'paused', muted: true }), 'next,play,previous,unmute,volume')
  assert.equal(offers({ state: 'idle' }), 'mute,play,volume')
  assert.equal(offers({ state: 'idle', attributes: {} }), 'mute,play')
  for (const state of ['unavailable', 'unknown', 'off', 'standby', 'buffering']) assert.equal(offers({ state }), '', state)
})

/** The card as it is on the first touch: its code is there, and the first reading is on its way. */
function touched(prepare: Partial<ReturnType<typeof setup>['input']> = {}) {
  const all = setup()
  Object.assign(all.input, prepare)
  all.sheet.sync()
  assert.deepEqual(all.calls, [{ op: 'read' }])
  return all
}

test('the first press shows at once, follows the first reading, and is sent exactly once', async () => {
  const { sheet, writes, calls, change, pass } = touched()
  void sheet.first('volume', 40, 1000, () => true)
  assert.deepEqual([view(sheet).pending, view(sheet).sending, view(sheet).wanted], ['volume', true, 40])
  await settled()
  assert.deepEqual(writes(), [{ op: 'volume', player: first.id, revision: first.revision, percent: 40 }])
  assert.equal(calls[0].op, 'read')
  assert.equal(calls.filter(call => call.op === 'read').length, 2, 'one reading before the press and one after')
  assert.equal(view(sheet).pending, 'volume', 'not claimed before the speaker reports it')
  change({ percent: 40 })
  await pass(1000)
  assert.deepEqual([view(sheet).pending, view(sheet).current?.percent, view(sheet).note], [undefined, 40, ''])
  assert.equal(writes().length, 1)
})

test('a reading that fails says nothing of a press that has not gone out', async () => {
  for (const early of [true, false]) {
    const { sheet, input, writes, pass } = touched(early ? { slow: 2000, readError: 'rejected' } : {})
    await settled()
    const said = new Set<string>()
    // While it waits, the card says so and no note.
    sheet.subscribe(({ pending, note }) => { if (note && !pending) said.add(note) })
    if (early) void sheet.first('pause', undefined, 1000, () => true)
    else {
      // Refused for its reading, so it waits for the next one, which is lost.
      Object.assign(input, { slow: 1000, writeErrors: ['conflict'], readError: 'unavailable' })
      void sheet.act(view(sheet).current!, 'pause')
      await settled()
    }
    await pass(early ? 2000 : 1000)
    assert.deepEqual([[...said], view(sheet).pending], [[], 'pause'])
    input.readError = ''
    await pass(2000)
    assert.deepEqual([[...said], view(sheet).pending, writes().length], [[], 'pause', early ? 1 : 2])
  }
})

test('a press that has gone out ends its wait also when no reading comes back', async () => {
  const { sheet, input, pass } = touched()
  await settled()
  input.readError = 'unavailable'
  void sheet.act(view(sheet).current!, 'pause')
  await settled()
  await pass(5000)
  assert.deepEqual([view(sheet).pending, view(sheet).note], ['pause', ''])
  await pass(1000)
  assert.deepEqual([view(sheet).pending, view(sheet).note], [undefined, 'No confirmation'])
})

test('a second tap while the first waits is not a second command', async () => {
  const { sheet, writes } = touched()
  void sheet.first('pause', undefined, 1000, () => true)
  void sheet.first('pause', undefined, 1000, () => true)
  void sheet.first('next', undefined, 1000, () => true)
  await settled()
  assert.deepEqual(writes(), [{ op: 'pause', player: first.id, revision: first.revision }])
})

test('a first press that the reading does not support is not sent, and says so', async () => {
  const cases: [Player['actions'][number], boolean, Partial<Player>, string][] = [
    ['mute', true, { actions: ['pause', 'next'] }, 'Not possible now'],
    ['next', false, {}, 'Player changed · try again'],
  ]
  for (const [op, same, patch, note] of cases) {
    const { sheet, writes, pass } = touched({ players: [{ ...first, ...patch }, second] })
    void sheet.first(op, undefined, 1000, () => same)
    await settled()
    assert.deepEqual([writes(), view(sheet).pending, view(sheet).sending, view(sheet).note], [[], undefined, false, note])
    await pass(8000)
    assert.equal(view(sheet).note, '', 'the artist comes back')
  }
  // A pause means the speaker, not the track.
  const { sheet, writes } = touched()
  void sheet.first('pause', undefined, 1000, () => false)
  await settled()
  assert.equal(writes().length, 1)
})

test('a first press ends with the session, the surface or the reading it was made for', async () => {
  const other = touched()
  void other.sheet.first('pause', undefined, 1000, () => true)
  other.input.epoch = 8
  other.sheet.sync()
  await settled()
  assert.deepEqual([other.writes(), view(other.sheet).pending], [[], undefined])
  const covered = touched()
  void covered.sheet.first('pause', undefined, 1000, () => true)
  covered.input.epoch = undefined
  covered.sheet.sync()
  await settled()
  assert.deepEqual([covered.writes(), view(covered.sheet).pending], [[], undefined])
  const failed = touched({ readError: 'unavailable' })
  void failed.sheet.first('pause', undefined, 1000, () => true)
  await settled()
  assert.deepEqual([failed.writes(), view(failed.sheet).pending, view(failed.sheet).note, failed.sheet.ended()], [[], undefined, 'Controls unavailable', false])
  const lost = touched({ players: [second] })
  void lost.sheet.first('pause', undefined, 1000, () => true)
  await settled()
  assert.deepEqual([lost.writes(), view(lost.sheet).pending, view(lost.sheet).note, lost.sheet.ended()], [[], undefined, 'Controls unavailable', true])
  await lost.pass(8000)
  assert.equal(view(lost.sheet).note, '', 'the artist comes back')
})

test('the launch gets the address of a reading made for it, and none for another session', async () => {
  const { input, sheet } = touched()
  input.launcher = 'https://music.test/'
  await settled()
  assert.equal(await sheet.address(), input.launcher)
  input.launcher = undefined
  assert.equal(await sheet.address(), undefined, 'an older address is not used')
  input.launcher = 'https://music.test/'
  const late = sheet.address()
  input.epoch = 8
  sheet.sync()
  assert.equal(await late, undefined)
  input.epoch = undefined
  assert.equal(await sheet.address(), undefined)
})

test('a press is not sent later than five seconds after it was made, however late the reading comes', async () => {
  for (const [op, percent] of [['next', undefined], ['pause', undefined], ['volume', 40]] as const) {
    const { sheet, writes, pass } = touched({ slow: 15_000 })
    void sheet.first(op, percent, 1000, () => true)
    await pass(4000)
    assert.equal(view(sheet).pending, op)
    await pass(1000)
    assert.deepEqual([view(sheet).pending, view(sheet).sending, view(sheet).note], [undefined, false, 'Not sent · try again'])
    await pass(11_000)
    assert.equal(view(sheet).current?.id, first.id, 'the reading itself is still used')
    assert.deepEqual(writes(), [], op)
  }
  // The time its code took counts too.
  const coded = touched({ slow: 2000, time: 5000 })
  void coded.sheet.first('next', undefined, 1000, () => true)
  await coded.pass(3000)
  assert.deepEqual([coded.writes(), view(coded.sheet).note], [[], 'Not sent · try again'])
  const young = touched({ slow: 3000 })
  void young.sheet.first('next', undefined, 1000, () => true)
  await young.pass(3000)
  assert.equal(young.writes().length, 1)
})

test('a press on a speaker that was read waits for no other reading, so nothing can come in between', async () => {
  const { sheet, input, writes, pass } = touched()
  await settled()
  input.slow = 15_000
  void sheet.read()
  void sheet.act(view(sheet).current!, 'next')
  await settled()
  input.epoch = undefined
  sheet.sync()
  assert.equal(writes().length, 1)
  await pass(15_000)
  assert.deepEqual([writes().length, view(sheet).note], [1, ''])
})

test('a press that was refused for its reading waits for the next one, and not for longer than it is young', async () => {
  for (const [slow, sent, note] of [[3000, 2, 'No confirmation'], [15_000, 1, 'Not sent · try again']] as const) {
    const { sheet, input, writes, change, pass } = touched()
    await settled()
    Object.assign(input, { slow, writeErrors: ['conflict'] })
    change({})
    void sheet.act(view(sheet).current!, 'volume', 70)
    let said = ''
    for (let seconds = 0; seconds < 20 && !said; seconds++) {
      await pass(1000)
      said = view(sheet).note
    }
    assert.deepEqual([writes().length, said], [sent, note])
  }
})

test('the second try goes by a reading that began after the refusal, not by one that was under way', async () => {
  const { sheet, input, writes, change, pass } = touched()
  await settled()
  Object.assign(input, { slow: 1000, writeErrors: ['conflict'] })
  void sheet.read()
  void sheet.act(view(sheet).current!, 'volume', 70)
  await pass(1000)
  change({})
  await pass(1000)
  assert.deepEqual(writes().map(({ revision }) => revision), [first.revision, input.players[0].revision])
})

test('a press that still waits when its session goes says that it was not sent, and one that left does not', async () => {
  for (const waits of [true, false]) {
    const { sheet, input, writes } = touched({ slow: waits ? 2000 : 0 })
    if (!waits) await settled()
    void (waits ? sheet.first('pause', undefined, 1000, () => true) : sheet.act(view(sheet).current!, 'pause'))
    input.slow = 2000
    await settled()
    input.epoch = 8
    sheet.sync()
    assert.deepEqual([writes().length, view(sheet).note, view(sheet).pending], waits ? [0, 'Not sent · try again', undefined] : [1, '', undefined])
  }
})

test('Music Assistant does not open on a late answer', async () => {
  const { sheet, pass } = touched({ slow: 15_000, launcher: 'https://music.test/' })
  let opened: unknown = 'waiting'
  void sheet.address().then(url => { opened = url })
  await pass(5000)
  assert.equal(opened, undefined)
})
