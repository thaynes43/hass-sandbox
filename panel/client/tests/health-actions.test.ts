import assert from 'node:assert/strict'
import test from 'node:test'
import { createHealthActions, type HealthActionsView, type HealthIntent } from '../src/core/health-actions.ts'

/** A sheet on a made-up gateway. `replies` answers the taps in order; an error word refuses one. */
function sheet(replies: (string | Record<string, unknown>)[] = [], viewer = false, repairs?: Record<string, string>) {
  const clock = { at: 10_000 }
  const opened = viewer ? undefined : 7
  const sent: unknown[] = []
  const live: { epoch: number | undefined } = { epoch: opened }
  const actions = createHealthActions({
    epoch: opened, current: () => live.epoch, now: () => clock.at,
    request: async (epoch, body) => {
      assert.equal(epoch, 7)
      if (body.op === 'read') return { actions: ['recheck'], repairs }
      sent.push(body)
      const reply = replies.shift() ?? { confirmed: true }
      if (typeof reply === 'string') throw new Error(reply)
      return reply
    },
  })
  let view!: HealthActionsView
  actions.view.subscribe((next) => { view = next })
  return { actions, sent, live, clock, view: () => view, press: (intent: HealthIntent) => actions.press(intent) }
}
const settled = () => new Promise((resolve) => setImmediate(resolve))

test('a display that cannot act gets no buttons and sends nothing', async () => {
  const viewer = sheet([], true)
  await settled()
  assert.equal(viewer.view().ready, false)
  await viewer.press({ op: 'recheck' })
  assert.deepEqual(viewer.sent, [])
})

test('a first read that is refused as busy is asked once more, any other is not', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const [answers, asked, ready] of [
    [['busy', ''], 2, true], [['busy', 'busy', ''], 2, false], [['unavailable', ''], 1, false], [['busy', '', 'left'], 1, false],
  ] as const) {
    let reads = 0
    const actions = createHealthActions({
      epoch: 7, current: () => 7,
      request: async () => {
        const refused = answers[reads++]
        if (refused) throw new Error(refused)
        return { actions: ['recheck'] }
      },
    })
    let view!: HealthActionsView
    actions.view.subscribe((next) => { view = next })
    await settled()
    t.mock.timers.tick(1999)
    await settled()
    assert.deepEqual([reads, view.ready], [1, false])
    // A sheet that was closed meanwhile asks nothing.
    if (answers[2] === 'left') actions.destroy()
    t.mock.timers.tick(1)
    await settled()
    t.mock.timers.tick(60_000)
    await settled()
    assert.deepEqual([reads, view.ready], [asked, ready], answers.join())
  }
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
  assert.equal(view().note, 'Another display is busy with this. Try again.')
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
  const { sent, view, press } = sheet()
  await settled()
  assert.deepEqual(view().repairs, {})
  await press({ op: 'cancel', checker: 'Made-up printer' })
  const off = { op: 'auto', checker: 'Made-up printer', on: false, delay: 5, asked: false } as const
  await press(off)
  assert.deepEqual(sent, [{ op: 'cancel', checker: 'Made-up printer' }, off])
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

test('a new connection takes the buttons away and nothing is sent again', async () => {
  const { sent, view, press, live, actions } = sheet()
  await settled()
  live.epoch = 8
  await press({ op: 'recheck' })
  assert.deepEqual([view().ready, sent], [false, []])
  assert.match(view().note, /open it again/)
  live.epoch = 7
  await press({ op: 'recheck' })
  assert.deepEqual(sent, [])
  actions.destroy()
})
