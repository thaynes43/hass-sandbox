import assert from 'node:assert/strict'
import { test, type TestContext } from 'node:test'
import { firstRead, sheetKeys, within, type Keys, type Waiting } from '../src/core/first-read.ts'
import type { SessionState } from '../src/core/session.ts'
import { writable } from '../src/core/store.ts'

const settle = async () => { for (let turn = 0; turn < 5; turn++) await Promise.resolve() }

/** Answers in turn: an Error fails the read, `undefined` leaves it on its way, anything else answers it. */
function sheet(t: TestContext, answers: (Error | true | undefined)[], back = false) {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  if (!back) t.mock.method(Math, 'random', () => 0)
  const said: Waiting[] = []
  let reads = 0
  let reply: (value?: unknown) => void = () => {}
  let fail: (error: Error) => void = () => {}
  const first = firstRead(() => {
    const answer = answers[reads++]
    if (answer instanceof Error) return Promise.reject(answer)
    return answer ? Promise.resolve() : new Promise((resolve, reject) => { reply = resolve; fail = reject })
  }, waiting => said.push(waiting), back)
  return {
    first, said, reads: () => reads, reply: () => reply(), fail: (error: Error) => fail(error),
    async pass(ms: number) {
      t.mock.timers.tick(ms)
      await settle()
    },
  }
}
const gone = new Error('unavailable')

/** How often the page was told to say nothing for a while (core/opening.ts). */
let quiet = 0
Object.assign(globalThis, { document: { body: { classList: { toggle: (_name: string, on: boolean) => { quiet += Number(on) } } } } })

test('an answer counts only in the session it was asked in, and so does a failure', async () => {
  for (const answer of [() => 'saved', () => { throw gone }]) {
    for (const [asked, ends] of [[true, false], [true, true], [false, false]]) {
      const keys: Keys | undefined = asked ? { epoch: 1, back: false } : undefined
      let heard: unknown
      void within(keys, Promise.resolve().then(answer)).then(value => { heard = value }, (error: unknown) => { heard = error })
      if (keys && ends) keys.over = true
      await settle()
      await settle()
      assert.equal(heard !== undefined, asked && !ends)
    }
  }
})

test('a first read that fails is said, and asked again by itself after two seconds', async t => {
  const { said, reads, pass } = sheet(t, [gone, true])
  await settle()
  assert.deepEqual(said, ['lost'], 'the failure is on the sheet at once')
  await pass(1999)
  assert.equal(reads(), 1)
  await pass(1)
  assert.equal(reads(), 2)
  assert.deepEqual(said, ['lost', ''], 'the answer takes the words away')
  await pass(120_000)
  assert.equal(reads(), 2, 'nothing is read after the answer')
})

test('a first read has nothing to tell until it fails: that it waits is on the sheet from the start', async t => {
  const { said, reads, reply, pass } = sheet(t, [undefined])
  await pass(120_000)
  reply()
  await settle()
  assert.deepEqual([said, reads()], [[], 1])
})

test('it keeps asking for as long as it says so, less and less often, one read at a time', async t => {
  const { said, reads, pass } = sheet(t, [...Array<Error>(9).fill(gone), undefined])
  await settle()
  const waits = [2000, 4000, 8000, 16_000, 30_000, 30_000, 30_000]
  for (const [at, wait] of waits.entries()) {
    await pass(wait - 1)
    assert.equal(reads(), at + 1, `not before ${wait} ms`)
    await pass(1)
    assert.equal(reads(), at + 2, `after ${wait} ms`)
  }
  assert.deepEqual(said, ['lost'], 'the words stand still meanwhile')
  await pass(30_000)
  await pass(30_000)
  await pass(300_000)
  assert.equal(reads(), 10, 'an answer on its way is waited for')
  assert.deepEqual(said, ['lost'], 'also while it takes long')
})

test('Try again asks at once, says so, and never beside a read on its way', async t => {
  const { first, said, reads, fail, pass } = sheet(t, [gone, undefined, true])
  await settle()
  first.again()
  first.again()
  await settle()
  assert.equal(reads(), 2)
  assert.deepEqual(said, ['lost', 'again'])
  await pass(10_000)
  assert.equal(reads(), 2, 'the wait that ran before it is over')
  fail(gone)
  await settle()
  assert.deepEqual(said, ['lost', 'again', 'lost'])
  first.again()
  await settle()
  assert.deepEqual(said, ['lost', 'again', 'lost', 'again', ''])
  first.again()
  await settle()
  assert.equal(reads(), 3, 'nothing is asked after the answer')
})

test('a clear no is not asked again: this display may not, or the gateway has no such card', async t => {
  for (const cause of [403, 404, 422]) {
    const { first, said, reads, pass } = sheet(t, [new Error('unavailable', { cause }), true])
    await settle()
    await pass(120_000)
    first.again()
    await pass(120_000)
    assert.equal(reads(), 1, String(cause))
    assert.deepEqual(said, ['no'], String(cause))
    t.mock.timers.reset()
  }
})

test('a clear no does not end it for a sheet that had its answer: that is said, and asked again', async t => {
  for (const cause of [403, 404, 422]) {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    t.mock.method(Math, 'random', () => 0)
    const said: Waiting[] = []
    let asked = 0
    const first = firstRead(async () => {
      if (++asked < 3) throw new Error('unavailable', { cause })
    }, waiting => said.push(waiting), false, true)
    for (const wait of [0, 2000, 4000, 120_000]) {
      t.mock.timers.tick(wait)
      await settle()
    }
    assert.deepEqual([asked, said], [3, ['lost', '']], String(cause))
    first.close()
    t.mock.timers.reset()
    t.mock.restoreAll()
  }
})

test('a fault, a full gateway and a lost answer are asked again', async t => {
  for (const cause of [409, 429, 500, 502, 503, 504, undefined]) {
    const { said, reads, pass } = sheet(t, [new Error('unavailable', { cause }), true])
    await settle()
    await pass(2000)
    assert.equal(reads(), 2, String(cause))
    assert.deepEqual(said, ['lost', ''], String(cause))
    t.mock.timers.reset()
  }
})

test('displays that come back together do not all ask at once, and do not fall into step later', async t => {
  const random = t.mock.method(Math, 'random', () => 0.6)
  const before = quiet
  const { said, reads, pass } = sheet(t, [gone, gone, true], true)
  await settle()
  assert.equal(reads(), 0)
  assert.equal(quiet, before + 1, 'nobody has pressed anything, so the time until the words begins here')
  await pass(1599)
  assert.equal(reads(), 0)
  await pass(1)
  assert.equal(reads(), 1)
  random.mock.mockImplementation(() => 0.25)
  await pass(2599)
  assert.equal(reads(), 1)
  await pass(1)
  assert.equal(reads(), 2)
  await pass(4249)
  assert.equal(reads(), 2)
  await pass(1)
  assert.equal(reads(), 3)
  assert.deepEqual(said, ['lost', ''])
})

test('a closed sheet asks and says nothing more', async t => {
  const waiting = sheet(t, [gone, true])
  await settle()
  waiting.first.close()
  await waiting.pass(120_000)
  assert.equal(waiting.reads(), 1)
  assert.deepEqual(waiting.said, ['lost'])
  t.mock.timers.reset()
  const asking = sheet(t, [undefined, true])
  asking.first.close()
  asking.fail(gone)
  await asking.pass(120_000)
  assert.equal(asking.reads(), 1)
  assert.deepEqual(asking.said, [])
})

const live = {
  phase: 'live', requestedViewId: 'home', viewId: 'home', epoch: 4, available: true, stale: false, denied: false,
  grants: ['a'], cards: ['timer', 'countdown'],
} as unknown as SessionState
const away = { phase: 'connecting', epoch: null, grants: undefined, cards: undefined } as const

function follow(card?: string, from: Partial<SessionState> = {}) {
  const link = writable<SessionState>({ ...live, ...from })
  const seen: (Keys | undefined)[] = []
  sheetKeys(link, card).subscribe(keys => seen.push(keys))
  return {
    first: seen[0],
    told: () => seen.length,
    then(change: Partial<SessionState>) {
      link.set({ ...live, ...change })
      return seen.at(-1)
    },
  }
}

test('the keys of a sheet stand while the connection is away, and a new session brings new ones', () => {
  const { first, then } = follow('countdown')
  assert.deepEqual(first, { epoch: 4, back: false, had: undefined })
  assert.equal(then({ seq: 2 }), first, 'a reading changes nothing')
  for (const gap of [
    away, { ...away, phase: 'syncing' as const }, { ...away, phase: 'live' as const, epoch: 4, available: false },
    { stale: true, epoch: 5 }, { denied: true, epoch: 5 }, { viewId: 'rooms/one', epoch: 5 }, { requestedViewId: 'rooms/one', epoch: 5 },
  ]) assert.equal(then(gap), first)
  assert.deepEqual(then({ epoch: 5 }), { epoch: 5, back: true, had: undefined })
  assert.deepEqual(then({ epoch: 6 }), { epoch: 6, back: true, had: undefined }, 'also without a gap that was seen')
})

test('keys are over with their session, also when no gap was seen, and with their sheet', () => {
  for (const gap of [away, { stale: true }, { available: false }, { denied: true }, { epoch: 5 }, { grants: [] }]) {
    const { first, then } = follow('countdown')
    then({ seq: 2 })
    assert.equal(first!.over, undefined, 'a reading ends nothing')
    then(gap)
    assert.equal(first!.over, true)
    assert.equal(then({ epoch: 6 })!.over, undefined, 'the next ones are not')
  }
  let keys: Keys | undefined
  sheetKeys(writable<SessionState>(live), 'countdown').subscribe(next => { keys = next })()
  assert.equal(keys!.over, true)
})

test('that a sheet had its answer is known in every session after that, but not to a display that only looked', () => {
  const { first, then } = follow('countdown')
  assert.equal(then({ epoch: 5 })!.had, undefined, 'nothing was read yet')
  first!.had = true
  assert.equal(then({ epoch: 6 })!.had, undefined, 'an answer of a session that is over')
  then({ epoch: 6 })!.had = true
  then(away)
  assert.equal(then({ epoch: 6 })!.had, true)
  assert.equal(then({ epoch: 7 })!.had, true, 'also when the one between had none')
  then({ epoch: 8, grants: [] })
  assert.equal(then({ epoch: 9 })!.had, undefined)
})

test('it tells of other keys only, and not of every message', () => {
  // Svelte takes an object from a store as a new one each time. A sheet would build its buttons anew with
  // every reading, and "Tap again to cancel" would be gone before the second tap.
  for (const card of ['countdown', 'lunch', undefined]) {
    const { told, then } = follow(card)
    for (let seq = 1; seq < 5; seq++) then({ seq })
    then(away)
    assert.equal(told(), 1)
    then({ epoch: 5 })
    then({ epoch: 5, seq: 9 })
    assert.equal(told(), card === 'lunch' ? 1 : 2)
  }
  const viewer = follow('countdown', { grants: [] })
  viewer.then({ grants: [], seq: 2 })
  assert.equal(viewer.told(), 1)
})

test('a restarted gateway that comes back with the same number is a new session', () => {
  const { first, then } = follow('countdown')
  then(away)
  const next = then({ epoch: 4 })
  assert.notEqual(next, first)
  assert.deepEqual(next, { epoch: 4, back: true, had: undefined })
})

test('a display that may only look, and a gateway without the card, get no keys', () => {
  assert.equal(follow('countdown', { grants: undefined }).first, undefined)
  assert.equal(follow('countdown', { grants: [] }).first, undefined)
  assert.equal(follow('lunch').first, undefined)
  assert.deepEqual(follow().first, { epoch: 4, back: false, had: undefined }, 'a sheet that reads needs no name')
  const { then } = follow('countdown')
  assert.equal(then({ epoch: 5, grants: [], cards: undefined }), undefined, 'also when it was allowed before')
  assert.deepEqual(then({ epoch: 6 }), { epoch: 6, back: true, had: undefined })
  assert.deepEqual(follow('countdown', away).then({}), { epoch: 4, back: true, had: undefined }, 'a sheet opened without a connection gets them with it')
})
