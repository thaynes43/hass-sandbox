import assert from 'node:assert/strict'
import { test } from 'node:test'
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

function setup(key = first.home, viewer = false) {
  const calls: Record<string, unknown>[] = []
  const input = { launcher: undefined as unknown, epoch: 7, time: 1000, players: [first, second], readError: false, busy: false, writeError: '', result: { sent: true } }
  const sheet = musicSheet(key, viewer ? undefined : 7, epoch => input.epoch === epoch, async (name, epoch, body) => {
    assert.equal(name, 'music')
    assert.equal(epoch, 7)
    calls.push(body)
    if (body.op === 'read') {
      if (input.busy) throw new Error('busy')
      if (input.readError) throw new Error('unavailable')
      return { players: structuredClone(input.players), launcher: input.launcher }
    }
    if (input.writeError) throw new Error(input.writeError)
    return input.result
  }, 'https://panel.test', () => input.time)
  return { input, calls, sheet, writes: () => calls.filter(call => call.op !== 'read') }
}

test('the viewer never calls the gateway, even when a live epoch appears later', async () => {
  const { sheet, calls } = setup(first.id, true)
  await sheet.read()
  sheet.select(first.id)
  await sheet.act(first, 'next')
  assert.deepEqual(calls, [])
  assert.equal(view(sheet).current, undefined)
})

test('a failed initial read or unrecognized opener stays read-only, never defaults to the first player', async () => {
  for (const scenario of ['failed', 'missing', 'duplicate', 'bad action', 'bad percent', 'bad revision']) {
    const { sheet, input, calls } = setup(scenario === 'missing' ? 'unknown' : first.id)
    if (scenario === 'failed') input.readError = true
    if (scenario === 'duplicate') input.players.push(first)
    if (scenario === 'bad action') input.players[0] = { ...first, actions: ['constructor' as 'on'] }
    if (scenario === 'bad percent') input.players[0] = { ...first, percent: 101 }
    if (scenario === 'bad revision') input.players[0] = { ...first, revision: 'old' }
    await sheet.read()
    input.readError = false
    input.players = [first, second]
    await sheet.read()
    assert.equal(view(sheet).current, undefined, scenario)
    assert.deepEqual(calls, [{ op: 'read' }])
  }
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
  assert.equal(view(sheet).current, start, 'an unchanged poll does not interrupt a drag')
  sheet.select(second.id)
  sheet.select(first.id)
  await sheet.act(start, 'next')
  const again = view(sheet).current!
  input.players[0] = { ...first, revision: 'e'.repeat(32), actions: ['pause'] }
  await sheet.read()
  await sheet.act(again, 'pause')
  await sheet.act(view(sheet).current!, 'next')
  const current = view(sheet).current!
  input.epoch = 8
  await sheet.act(current, 'pause')
  input.epoch = 7
  await sheet.read()
  await sheet.act(current, 'pause')
  assert.equal(view(sheet).current, undefined)
  assert.deepEqual(writes(), [])
})

test('ACK never sets the level, duplicate taps are ignored and a timeout only reads', async () => {
  const { sheet, input, writes } = setup()
  await sheet.read()
  const player = view(sheet).current!
  for (const percent of [undefined, 25, NaN, Infinity, 0.1, -1, 101]) await sheet.act(player, 'volume', percent)
  assert.deepEqual(writes(), [])
  const sending = sheet.act(player, 'volume', 29)
  assert.equal(view(sheet).pending, true)
  await sheet.act(player, 'previous')
  await sending
  sheet.select(second.id)
  assert.equal(view(sheet).current?.percent, 25)
  assert.equal(view(sheet).pending, true)
  input.time += 3000
  await sheet.read()
  assert.equal(view(sheet).pending, false)
  assert.equal(view(sheet).note, 'No confirmation')
  assert.deepEqual(writes(), [{ op: 'volume', player: first.id, revision: first.revision, percent: 29 }])
  input.players[0] = { ...first, percent: 29, revision: '9'.repeat(32) }
  await sheet.read()
  assert.equal(view(sheet).current?.percent, 29)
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

test('failure codes never cause a retry, forward an error, or optimistically mute', async () => {
  for (const failure of ['conflict', 'busy', 'rejected', 'internal data', '']) {
    const { sheet, input, writes } = setup()
    input.writeError = failure
    input.result.sent = false
    await sheet.read()
    await sheet.act(view(sheet).current!, 'mute')
    assert.equal(view(sheet).current?.muted, false)
    assert.equal(view(sheet).pending, false)
    assert.doesNotMatch(view(sheet).note, /internal data/)
    assert.deepEqual(writes(), [{ op: 'mute', player: first.id, revision: first.revision }])
  }
})

test('late reads and writes cannot repopulate a dismissed sheet', async () => {
  const opening = setup()
  const pending = opening.sheet.read()
  opening.sheet.close()
  await pending
  assert.equal(view(opening.sheet).current, undefined)
  const { sheet, calls } = setup()
  await sheet.read()
  const sending = sheet.act(view(sheet).current!, 'next')
  sheet.close()
  await sending
  assert.equal(view(sheet).current, undefined)
  assert.equal(calls.length, 2)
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

test('only a separate canonical HTTPS root on a live music read offers a launcher', async () => {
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
  assert.equal(view(sheet).launcher?.url, input.launcher)
  assert.equal(view(sheet).launched, false)
})

test('only a fresh press opens the launcher and reads keep the frame only while the grant persists', async () => {
  const { sheet, input, writes } = setup()
  input.launcher = 'https://music.test/'
  await sheet.read()
  const initial = view(sheet).launcher!
  sheet.launch({ ...initial })
  assert.equal(view(sheet).launched, false)
  sheet.launch(initial)
  const current = view(sheet).current!
  await sheet.act(current, 'next')
  sheet.select(second.id)
  await sheet.read()
  assert.equal(view(sheet).current, current)
  assert.equal(view(sheet).launched, true)
  sheet.back()
  await sheet.read()
  assert.equal(view(sheet).launched, false)
  sheet.launch(initial)
  input.launcher = 'https://other.test/'
  await sheet.read()
  assert.equal(view(sheet).launched, false)
  input.launcher = initial.url
  await sheet.read()
  sheet.launch(initial)
  assert.equal(view(sheet).launched, false)
  sheet.launch(view(sheet).launcher!)
  assert.equal(view(sheet).launched, true)
  input.launcher = undefined
  await sheet.read()
  assert.equal(view(sheet).launched, false)
  assert.equal(view(sheet).launcher, undefined)
  assert.deepEqual(writes(), [])
})

test('confirmation, session loss and failed reads prevent opening or retaining a frame', async () => {
  for (const failure of ['epoch', 'error', 'opening player removed']) {
    const { sheet, input, writes } = setup()
    input.launcher = 'https://music.test/'
    await sheet.read()
    const target = view(sheet).launcher!
    await sheet.act(view(sheet).current!, 'off')
    sheet.launch(target)
    assert.equal(view(sheet).launched, false)
    sheet.select(first.id)
    sheet.launch(target)
    assert.equal(view(sheet).launched, true)
    if (failure === 'epoch') input.epoch++
    if (failure === 'error') input.readError = true
    if (failure === 'opening player removed') input.players = [second]
    await sheet.read()
    sheet.launch(target)
    assert.equal(view(sheet).launcher, undefined)
    assert.ok(!view(sheet).launched)
    assert.deepEqual(writes(), [])
  }
})


test('a busy read keeps the open player while permission loss closes it', async () => {
  const { input, sheet, writes } = setup()
  input.launcher = 'https://music.test/'
  await sheet.read()
  sheet.launch(view(sheet).launcher!)
  input.busy = true
  await sheet.read()
  assert.equal(view(sheet).launched, true)
  input.busy = false
  input.readError = true
  await sheet.read()
  assert.equal(view(sheet).launched, false)
  assert.deepEqual(writes(), [])
})
