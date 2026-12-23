import assert from 'node:assert/strict'
import test from 'node:test'
import { createHealthActions, type HealthActionsView, type HealthIntent } from '../src/core/health-actions.ts'

/** A sheet on a made-up gateway. `replies` answers the taps in order; an error word refuses one. */
function sheet(replies: (string | Record<string, unknown>)[] = [], viewer = false) {
  const opened = viewer ? undefined : 7
  const sent: unknown[] = []
  const live: { epoch: number | undefined } = { epoch: opened }
  const actions = createHealthActions({
    epoch: opened, current: () => live.epoch,
    request: async (epoch, body) => {
      assert.equal(epoch, 7)
      if (body.op === 'read') return { actions: ['recheck'] }
      sent.push(body)
      const reply = replies.shift() ?? { confirmed: true }
      if (typeof reply === 'string') throw new Error(reply)
      return reply
    },
  })
  let view!: HealthActionsView
  actions.view.subscribe((next) => { view = next })
  return { actions, sent, live, view: () => view, press: (intent: HealthIntent) => actions.press(intent) }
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
  const { sent, view, press } = sheet()
  await settled()
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent], [true, []])
  t.mock.timers.tick(3999)
  assert.equal(view().armed, true)
  t.mock.timers.tick(1)
  assert.equal(view().armed, false)
  await press({ op: 'clear' })
  // Another tap in between takes the arming away.
  await press({ op: 'recheck' })
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent], [true, [{ op: 'recheck' }]])
  await press({ op: 'clear' })
  assert.deepEqual([view().armed, sent.at(-1)], [false, { op: 'clear' }])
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
