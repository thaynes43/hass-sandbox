import assert from 'node:assert/strict'
import test from 'node:test'
import { createHealthActions, type HealthActionsView, type HealthIntent } from '../src/core/health-actions.ts'
import { writable } from '../src/core/store.ts'

/** A sheet on a made-up gateway. `replies` answers the taps in order; an error word refuses one. */
function sheet(replies: (string | Record<string, unknown>)[] = [], viewer = false, repairs?: Record<string, string>) {
  const clock = { at: 10_000 }
  const sent: unknown[] = []
  const on: number[] = []
  const link = writable(viewer ? undefined : 7)
  const live = { get epoch() { return link.get() }, set epoch(next) { link.set(next) } }
  const actions = createHealthActions({
    link, current: () => live.epoch, now: () => clock.at,
    request: async (epoch, body) => {
      assert.equal(epoch, live.epoch)
      if (body.op === 'read') return { actions: ['recheck'], repairs }
      sent.push(body)
      on.push(epoch)
      const reply = replies.shift() ?? { confirmed: true }
      if (typeof reply === 'string') throw new Error(reply)
      return reply
    },
  })
  let view!: HealthActionsView
  actions.view.subscribe((next) => { view = next })
  return { actions, sent, on, live, clock, view: () => view, press: (intent: HealthIntent) => actions.press(intent) }
}
const settled = () => new Promise((resolve) => setImmediate(resolve))

test('a display that cannot act gets no buttons and sends nothing', async () => {
  const viewer = sheet([], true)
  await settled()
  assert.equal(viewer.view().ready, false)
  await viewer.press({ op: 'recheck' })
  assert.deepEqual(viewer.sent, [])
})

test('a first read that fails is said and asked again, a clear no is not, and a closed sheet asks nothing', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  t.mock.method(Math, 'random', () => 0)
  for (const [answers, asked, ready] of [
    [[429, 0], 2, true], [[503, 504, 0], 3, true], [[403, 0], 1, false], [[422, 0], 1, false], [[503, 0, 'left'], 1, false],
  ] as const) {
    let reads = 0
    const actions = createHealthActions({
      link: writable(null), current: () => 7,
      request: async () => {
        const cause = answers[reads++]
        if (cause) throw new Error('unavailable', { cause })
        return { actions: ['recheck'] }
      },
    })
    let view!: HealthActionsView
    actions.view.subscribe((next) => { view = next })
    await settled()
    t.mock.timers.tick(1999)
    await settled()
    assert.deepEqual([reads, view.ready, view.waiting], [1, false, asked === 1 && answers[2] !== 'left' ? 'no' : 'lost'])
    // A sheet that was closed meanwhile asks nothing.
    if (answers[2] === 'left') actions.destroy()
    for (const wait of [1, 4000, 60_000]) {
      t.mock.timers.tick(wait)
      await settled()
    }
    assert.deepEqual([reads, view.ready], [asked, ready], answers.join())
    if (ready) assert.equal(view.waiting, '')
  }
})

test('a new session is asked by itself, not in the same moment on every display, and never for the old one', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  t.mock.method(Math, 'random', () => 0.5)
  const { live, view } = sheet([], false, { Printer: 'restart it' })
  await settled()
  assert.equal(view().ready, true)
  live.epoch = 8
  await settled()
  assert.deepEqual([view().ready, view().repairs], [false, {}])
  t.mock.timers.tick(1499)
  await settled()
  assert.equal(view().ready, false)
  live.epoch = 9
  t.mock.timers.tick(1)
  await settled()
  assert.equal(view().ready, false, 'the read for the session before is not sent')
  t.mock.timers.tick(1499)
  await settled()
  assert.deepEqual([view().ready, view().repairs], [true, { Printer: 'restart it' }])
})

test('a tap is sent once, and only its own confirmation counts', async () => {
  const { sent, view, press, actions } = sheet([{ confirmed: true, asked: '2031-12-15T09:30:20' }, { confirmed: false }, 'conflict'])
  await settled()
  assert.equal(view().ready, true)
  const first = press({ op: 'recheck' })
  assert.deepEqual(view().sending, { op: 'recheck' })
  // The second tap of a double tap finds the first on its way.
  await press({ op: 'recheck' })
  await first
  assert.deepEqual([sent.length, view().sending, view().asked, view().note], [1, null, '2031-12-15T09:30:20', ''])
  await press({ op: 'mute', checker: 'Made-up check', days: 7 })
  assert.equal(view().note, 'Not confirmed. See the list.')
  await press({ op: 'unmute', checker: 'Made-up check' })
  assert.equal(view().note, 'Already changed. See the list.')
  assert.equal(sent.length, 3)
  assert.equal(view().asked, '2031-12-15T09:30:20')
  actions.destroy()
})

test('a note goes after eight seconds or with its page', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { view, press, actions } = sheet(['busy', 'busy', 'rejected'])
  await settled()
  await press({ op: 'recheck' })
  t.mock.timers.tick(7999)
  assert.equal(view().note, 'An earlier request is still open. Try again in a minute.')
  t.mock.timers.tick(1)
  assert.equal(view().note, '')
  // The page of the note is left. The next note still has its own eight seconds.
  await press({ op: 'recheck' })
  t.mock.timers.tick(5000)
  actions.leave()
  assert.equal(view().note, '')
  await press({ op: 'recheck' })
  t.mock.timers.tick(7999)
  assert.equal(view().note, 'Not accepted')
  t.mock.timers.tick(1)
  assert.equal(view().note, '')
  // A question on another page is no longer open either.
  await press({ op: 'clear' })
  actions.leave()
  assert.equal(view().armed, null)
})

test('clearing takes a second tap inside its window', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { sent, view, press, clock } = sheet()
  await settled()
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent], [{ op: 'clear' }, []])
  // The second tap of an accidental double tap answers nothing.
  clock.at += 499
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent], [{ op: 'clear' }, []])
  t.mock.timers.tick(3999)
  assert.ok(view().armed)
  t.mock.timers.tick(1)
  assert.equal(view().armed, null)
  await press({ op: 'clear' })
  // Another tap in between takes the arming away.
  await press({ op: 'recheck' })
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent], [{ op: 'clear' }, [{ op: 'recheck' }]])
  clock.at += 500
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent.at(-1)], [null, { op: 'clear' }])
})

test('a repair takes a second tap on the same check and sends the state the question was asked in', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const cures = { 'Made-up printer': 'power-cycle the made-up printer' }
  const { sent, view, press, clock } = sheet(['conflict'], false, cures)
  await settled()
  assert.deepEqual(view().repairs, cures)
  const asked = { op: 'repair', checker: 'Made-up printer', last: null } as const
  await press(asked)
  assert.deepEqual([view().armed, sent], [asked, []])
  clock.at += 499
  await press(asked)
  assert.deepEqual(sent, [])
  // The question about one check is no answer for another.
  clock.at += 1
  const other = { op: 'repair', checker: 'Made-up fans', last: null } as const
  await press(other)
  assert.deepEqual([view().armed, sent], [other, []])
  await press(asked)
  clock.at += 500
  // An automatic repair ran in between. The gateway has to see that this tap did not know of it.
  await press({ ...asked, last: '2031-12-15T09:30:20' })
  assert.deepEqual([view().armed, sent], [null, [asked]])
  assert.equal(view().note, 'Already changed. See the list.')
  await press(asked)
  t.mock.timers.tick(4000)
  assert.equal(view().armed, null)
  assert.equal(sent.length, 1)
})

test('cancel and the auto-repair settings take one tap, and no display repairs unless the gateway says so', async () => {
  const { sent, view, press, actions } = sheet()
  await settled()
  assert.deepEqual(view().repairs, {})
  await press({ op: 'cancel', checker: 'Made-up printer' })
  // It puts the repair off only, so the next countdown is no surprise.
  assert.equal(view().note, 'Cancelled. The next failed check starts a new countdown.')
  const off = { op: 'auto', checker: 'Made-up printer', on: false, delay: 5, asked: false } as const
  await press(off)
  assert.deepEqual([view().note, sent], ['', [{ op: 'cancel', checker: 'Made-up printer' }, off]])
  actions.destroy()
})

test('auto-repair that can start a repair at once takes a second tap on the same setting, with time to read', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { sent, view, press, clock } = sheet()
  await settled()
  const on = { op: 'auto', checker: 'Made-up printer', on: true, delay: 5, asked: true } as const
  await press(on)
  assert.deepEqual([view().armed, sent], [on, []])
  // Another delay or another check is another question.
  for (const other of [{ ...on, delay: 6 }, { ...on, checker: 'Made-up fans' }]) {
    clock.at += 5000
    await press(other)
    assert.deepEqual([view().armed, sent], [other, []])
  }
  await press(on)
  t.mock.timers.tick(11_999)
  assert.deepEqual(view().armed, on)
  t.mock.timers.tick(1)
  assert.equal(view().armed, null)
  await press(on)
  clock.at += 499
  await press(on)
  assert.deepEqual(sent, [])
  clock.at += 1
  await press(on)
  assert.deepEqual([view().armed, sent], [null, [on]])
})

test('a cancel that came too late is never shown as done', async () => {
  const { sent, view, press, actions } = sheet([{ confirmed: false, started: true }])
  await settled()
  await press({ op: 'cancel', checker: 'Made-up printer' })
  assert.deepEqual([view().note, view().sending, sent.length], ['Too late, the repair has started.', null, 1])
  actions.destroy()
})

test('after a new connection the keys work again once the gateway has said so, and no older tap counts', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const cures = { 'Made-up printer': 'power-cycle the made-up printer' }
  const { sent, on, view, press, live, clock, actions } = sheet([], false, cures)
  await settled()
  const repair = { op: 'repair', checker: 'Made-up printer', last: null } as const
  await press(repair)
  assert.deepEqual(view().armed, repair)
  live.epoch = 8
  // Whatever may be done here is asked for anew, and so is the question.
  assert.deepEqual([view().ready, view().repairs, view().armed], [false, {}, null])
  clock.at += 600
  await press(repair)
  assert.deepEqual([view().armed, sent], [null, []])
  t.mock.timers.tick(2000)
  await settled()
  assert.deepEqual([view().ready, view().repairs], [true, cures])
  await press({ op: 'cancel', checker: 'Made-up printer' })
  assert.deepEqual([sent, on], [[{ op: 'cancel', checker: 'Made-up printer' }], [8]])
  await press(repair)
  assert.deepEqual([view().armed, sent.length], [repair, 1])
  // The timer of the first question is gone with it.
  t.mock.timers.tick(3999)
  assert.deepEqual(view().armed, repair)
  actions.destroy()
})

test('while the link is out every tap says so, and none is sent later', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { sent, view, press, live, actions } = sheet()
  await settled()
  live.epoch = undefined
  for (let tap = 0; tap < 3; tap += 1) {
    await press({ op: 'recheck' })
    assert.equal(view().note, 'Not available now. Try again in a moment.')
    t.mock.timers.tick(8000)
    assert.equal(view().note, '')
  }
  // The same connection is back, so nothing has to be asked for again.
  live.epoch = 7
  assert.equal(view().ready, true)
  await settled()
  assert.deepEqual(sent, [])
  await press({ op: 'recheck' })
  assert.deepEqual(sent, [{ op: 'recheck' }])
  // A sheet that was closed follows no connection.
  actions.destroy()
  live.epoch = 9
  assert.equal(view().ready, true)
})

test('a sheet that opens while the link is out gets its keys when it is back', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const { view, live } = sheet([], true)
  await settled()
  assert.equal(view().ready, false)
  live.epoch = 7
  t.mock.timers.tick(2000)
  await settled()
  assert.equal(view().ready, true)
})
