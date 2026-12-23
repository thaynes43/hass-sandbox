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

test('a tap is sent once, and only its own confirmation counts', async () => {
  const { sent, view, press } = sheet([{ confirmed: true, asked: '2031-12-15T09:30:20' }, { confirmed: false }, 'conflict'])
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
  await press({ op: 'auto', checker: 'Made-up printer', on: false, delay: 5 })
  assert.deepEqual(sent, [{ op: 'cancel', checker: 'Made-up printer' }, { op: 'auto', checker: 'Made-up printer', on: false, delay: 5 }])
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
