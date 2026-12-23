import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { compile } from 'svelte/compiler'
import type { Model } from '../src/core/protocol.ts'
import { PanelSession } from '../src/core/commands.ts'
import { DEFAULT_TIMINGS } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import { BUTTONS, SHADES_VIEW_ID, UNITS, createShades, type Unit } from './shades/shades.ts'

// Offline shade controls (OP1201). Every model and ID here is made up; nothing leaves the process.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())

const MODEL: Model = { kitchen: { state: 'closed' }, dining: { state: 'open' }, one: { state: 'open' }, two: { state: 'closed' } }
const GRANTS: readonly string[] = [...new Set(BUTTONS.map((button) => button.actionId))]
const IDS = BUTTONS.map((button) => button.id)
const SCENES = (unit: Unit) => `${unit}-tilt ${unit}-open ${unit}-close`

/** A real session on the room view over a mock socket, with the controls bound to it. */
function rig(model: Model = MODEL, capabilities: readonly string[] = GRANTS) {
  const net = new MockNet()
  let next = 0
  const session = new PanelSession({
    connect: net.connect,
    initialViewId: SHADES_VIEW_ID,
    newRequestId: () => `r${++next}`,
    random: () => 1,
  })
  /** Opens the newest socket and answers its view request with a snapshot. */
  const sync = (epoch: number, current: Model = model) => {
    net.last.open()
    const requestId = net.last.sent.at(-1)?.requestId
    net.last.push({ type: 'snapshot', requestId, viewId: SHADES_VIEW_ID, epoch, seq: 0, available: true, model: current, schemaVersion: 1 })
  }
  session.start()
  sync(1)
  const shades = createShades(session, capabilities)
  return {
    net,
    session,
    shades,
    sync,
    view: (unit: Unit) => read(shades.view)[unit],
    /** A unit's status, observed value, note, and the buttons that take a press. */
    see: (unit: Unit) => {
      const { status, value, note, enabled } = read(shades.view)[unit]
      return [status, value, note, enabled.join(' ')]
    },
    commands: () => net.sockets.flatMap((socket) => socket.sent).filter((frame) => frame.type === 'command'),
    diff: (seq: number, changes: Model, removed: string[] = []) => net.last.push({ type: 'diff', epoch: 1, seq, changes, removed }),
    result: (requestId: string, status: string) => net.last.push({ type: 'result', requestId, status }),
  }
}

test('there are ten buttons, and a scene press sends one empty command, holds its group and proves nothing', () => {
  assert.deepEqual(
    BUTTONS.map((button) => [button.id, button.actionId, button.args]),
    [
      ['kitchen-tilt', 'kitchen.tilt', {}],
      ['kitchen-open', 'kitchen.open', {}],
      ['kitchen-close', 'kitchen.close', {}],
      ['dining-tilt', 'dining.tilt', {}],
      ['dining-open', 'dining.open', {}],
      ['dining-close', 'dining.close', {}],
      ['one-open', 'one.set', { open: true }],
      ['one-close', 'one.set', { open: false }],
      ['two-open', 'two.set', { open: true }],
      ['two-close', 'two.set', { open: false }],
    ],
  )
  const { session, shades, view, see, commands, diff, result } = rig()
  // A scene is offered whatever the group reads: no reading says a scene is already in effect.
  assert.deepEqual(see('kitchen'), ['ready', 'Closed', '', SCENES('kitchen')])
  assert.deepEqual(see('dining'), ['ready', 'Open', '', SCENES('dining')])

  assert.equal(shades.press('kitchen-tilt'), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'kitchen.tilt', args: {} }])
  // Pending at once, the reading shown is still the observed one, and no optimistic overlay is laid.
  assert.deepEqual(see('kitchen'), ['pending', 'Closed', 'Tilt Open sent', ''])
  assert.equal(view('kitchen').action, 'kitchen-tilt')
  assert.deepEqual(read(session.state).display, read(session.state).model)
  // Neither the same scene nor a sibling is taken while one is pending. The other group is its own.
  for (const id of ['kitchen-tilt', 'kitchen-open', 'kitchen-close']) assert.equal(shades.press(id), false, id)
  assert.deepEqual(see('dining'), ['ready', 'Open', '', SCENES('dining')])
  assert.equal(shades.press('dining-close'), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'dining.close', args: {} })

  // The acknowledgement and the confirmation end the command. Neither is read as an effect.
  result('r3', 'accepted')
  assert.deepEqual(see('kitchen'), ['pending', 'Closed', 'Tilt Open sent', ''])
  result('r3', 'confirmed')
  assert.deepEqual(see('kitchen'), ['unconfirmed', 'Closed', 'Sent, not confirmed', SCENES('kitchen')])
  assert.equal(view('kitchen').action, 'kitchen-tilt')
  assert.deepEqual(see('dining'), ['pending', 'Open', 'Close sent', ''])

  // Only the model moves the reading. A moving group takes no press, and a new reading ends "not confirmed".
  diff(1, { kitchen: { state: 'opening' } })
  assert.deepEqual(see('kitchen'), ['moving', 'Opening', '', ''])
  assert.equal(shades.press('kitchen-close'), false)
  diff(2, { kitchen: { state: 'open' } })
  assert.deepEqual(see('kitchen'), ['ready', 'Open', '', SCENES('kitchen')])

  // A scene whose group moved while it was pending ends as plain ready.
  diff(3, { dining: { state: 'closing' } })
  assert.deepEqual(see('dining'), ['pending', 'Closing', 'Close sent', ''])
  result('r4', 'confirmed')
  assert.deepEqual(see('dining'), ['moving', 'Closing', '', ''])
  diff(4, { dining: { state: 'closed' } })
  assert.deepEqual(see('dining'), ['ready', 'Closed', '', SCENES('dining')])

  // There is no other action, and after destroy nothing is sent.
  for (const id of ['kitchen-stop', 'one-tilt', 'kitchen.open', '']) assert.equal(shades.press(id), false, id)
  shades.destroy()
  assert.equal(shades.press('kitchen-open'), false)
  assert.equal(commands().length, 2)
})

test('a single shade is offered only the move it has not made, and only the model says it moved', () => {
  const { session, shades, see, commands, diff, result } = rig()
  assert.deepEqual(see('one'), ['ready', 'Open', '', 'one-close'])
  assert.deepEqual(see('two'), ['ready', 'Closed', '', 'two-open'])
  assert.equal(shades.press('one-open'), false)
  assert.equal(shades.press('two-close'), false)
  assert.equal(commands().length, 0)

  assert.equal(shades.press('one-close'), true)
  assert.deepEqual(commands(), [{ type: 'command', requestId: 'r3', epoch: 1, actionId: 'one.set', args: { open: false } }])
  assert.deepEqual(see('one'), ['pending', 'Open', 'Close sent', ''])
  assert.deepEqual(read(session.state).display, read(session.state).model)
  assert.equal(shades.press('one-close'), false)
  assert.equal(shades.press('one-open'), false)
  // The other shade and its group are not held by it.
  assert.deepEqual(see('dining'), ['ready', 'Open', '', SCENES('dining')])
  assert.equal(shades.press('two-open'), true)
  assert.deepEqual(commands()[1], { type: 'command', requestId: 'r4', epoch: 1, actionId: 'two.set', args: { open: true } })

  // The confirmation is not read as closed, so close is still the move on offer.
  result('r3', 'confirmed')
  assert.deepEqual(see('one'), ['ready', 'Open', '', 'one-close'])
  diff(1, { one: { state: 'closing' } })
  assert.deepEqual(see('one'), ['moving', 'Closing', '', ''])
  assert.equal(shades.press('one-open'), false)
  diff(2, { one: { state: 'closed' } })
  assert.deepEqual(see('one'), ['ready', 'Closed', '', 'one-open'])
  assert.equal(commands().length, 2)
})

test('a rejection, an error and a timeout each end as their own fault, show the observed reading and retry nothing', () => {
  for (const [id, unit, value, enabled] of [['kitchen-open', 'kitchen', 'Closed', SCENES('kitchen')], ['two-open', 'two', 'Closed', 'two-open']] as const) {
    for (const [ending, note] of [['rejected', 'Not accepted'], ['error', 'Failed'], ['timeout', 'No confirmation']] as const) {
      const { net, shades, view, see, commands, result } = rig()
      shades.press(id)
      // An acknowledged scene that is never confirmed is a fault, not a success.
      result('r3', 'accepted')
      if (ending === 'timeout') mock.timers.tick(DEFAULT_TIMINGS.commandTimeoutMs)
      else result('r3', ending)
      assert.deepEqual(see(unit), ['fault', value, note, enabled], `${id} ${ending}`)
      assert.deepEqual([view(unit).reason, view(unit).action], [ending, id])
      // An inbound frame keeps the link live while the session's own feedback expires.
      net.last.push({ type: 'heartbeat', id: 'h1', available: true })
      mock.timers.tick(DEFAULT_TIMINGS.feedbackMs)
      assert.equal(view(unit).status, 'fault', 'the fault outlives the session feedback')
      assert.equal(commands().length, 1, ending)

      // A late result for the ended command changes nothing. The next press starts clean.
      result('r3', 'confirmed')
      assert.equal(view(unit).status, 'fault', ending)
      assert.equal(shades.press(id), true)
      assert.equal(view(unit).status, 'pending')
      assert.equal(view(unit).reason, null)
      assert.equal(commands().length, 2, ending)
    }
  }
})

test('a button without an exact grant is never enabled, and a unit with none is denied', () => {
  // Each scene is granted by itself. One grant covers both moves of a single shade.
  const some = rig(MODEL, ['kitchen.open', 'one.set'])
  assert.deepEqual(some.see('kitchen'), ['ready', 'Closed', '', 'kitchen-open'])
  assert.deepEqual(some.see('dining'), ['denied', 'Open', 'Not enabled here', ''])
  assert.deepEqual(some.see('one'), ['ready', 'Open', '', 'one-close'])
  assert.deepEqual(some.see('two'), ['denied', 'Closed', 'Not enabled here', ''])
  for (const id of ['kitchen-tilt', 'kitchen-close', 'dining-open', 'two-open']) assert.equal(some.shades.press(id), false, id)
  assert.equal(some.commands().length, 0)

  for (const capabilities of [['*', 'kitchen.*', 'kitchen', 'open', 'kitchen.open.set', ' kitchen.open', 'one', 'set', 'one.set.open', 'one-open'], []]) {
    const { shades, view, commands } = rig(MODEL, capabilities)
    for (const unit of UNITS) assert.equal(view(unit).status, 'denied', unit)
    for (const id of IDS) assert.equal(shades.press(id), false, id)
    assert.equal(commands().length, 0)
  }
  // A display the gateway refuses is denied whatever it was granted.
  const { net, shades, see, commands } = rig()
  net.last.handlers.onClose(4403)
  for (const unit of UNITS) assert.deepEqual(see(unit), ['denied', 'Unavailable', 'Not enabled here', ''], unit)
  for (const id of IDS) assert.equal(shades.press(id), false, id)
  assert.equal(commands().length, 0)
})

test('a unit that is absent or invalid, an upstream that is down and another view leave nothing to press', () => {
  const { net, shades, see, commands, diff } = rig({ kitchen: { state: 'ajar' }, dining: 'open', one: { position: 40 } })
  for (const unit of UNITS) assert.deepEqual(see(unit), ['missing', 'Unavailable', '', ''], unit)
  for (const id of IDS) assert.equal(shades.press(id), false, id)

  // The model decides: the entry arrives, and goes again.
  diff(1, { two: { state: 'closed' } })
  assert.deepEqual(see('two'), ['ready', 'Closed', '', 'two-open'])
  assert.deepEqual(see('one'), ['missing', 'Unavailable', '', ''])
  diff(2, {}, ['two'])
  assert.deepEqual(see('two'), ['missing', 'Unavailable', '', ''])
  diff(3, MODEL)
  assert.deepEqual(see('dining'), ['ready', 'Open', '', SCENES('dining')])
  net.last.push({ type: 'heartbeat', id: 'h1', available: false })
  for (const unit of UNITS) assert.deepEqual(see(unit), ['missing', 'Unavailable', '', ''], unit)

  const other = rig()
  other.session.setView('home')
  for (const unit of UNITS) assert.deepEqual(other.see(unit), ['missing', 'Unavailable', '', ''], unit)
  for (const id of IDS) assert.equal(shades.press(id) || other.shades.press(id), false, id)
  assert.equal(commands().length + other.commands().length, 0)
})

test('a lost link shows the last readings as stale, ends commands in flight as faults and replays nothing', () => {
  const { net, shades, sync, see, commands } = rig()
  shades.press('dining-close')
  shades.press('one-close')
  net.last.drop()
  for (const [unit, value] of [['kitchen', 'Closed'], ['dining', 'Open'], ['one', 'Open'], ['two', 'Closed']] as const) {
    assert.deepEqual(see(unit), ['stale', value, 'Last known', ''], unit)
  }
  for (const id of IDS) assert.equal(shades.press(id), false, id)

  // Reconnected: both commands are faults, the others never had one, and no command was sent again.
  mock.timers.tick(DEFAULT_TIMINGS.backoffBaseMs)
  sync(1)
  assert.deepEqual(see('dining'), ['fault', 'Open', 'Connection lost', SCENES('dining')])
  assert.deepEqual(see('one'), ['fault', 'Open', 'Connection lost', 'one-close'])
  assert.deepEqual(see('kitchen'), ['ready', 'Closed', '', SCENES('kitchen')])
  assert.deepEqual(see('two'), ['ready', 'Closed', '', 'two-open'])
  assert.deepEqual(commands().map((frame) => frame.actionId), ['dining.close', 'one.set'])
})

test('the component compiles clean on theme roles, keeps the agreed hooks and stays test code', () => {
  const dir = new URL('./shades/', import.meta.url)
  const sources = Object.fromEntries(readdirSync(dir).map((name) => [name, readFileSync(new URL(name, dir), 'utf8')]))
  assert.deepEqual(Object.keys(sources).sort(), ['Shades.svelte', 'mount.ts', 'shades.ts'])
  for (const [name, source] of Object.entries(sources)) {
    assert.doesNotMatch(source, /\bfetch\b|WebSocket|XMLHttpRequest|EventSource|setTimeout|setInterval|Storage\b|callService|console\.|https?:\/\/|\{@html|runtime/, name)
  }
  assert.match(sources['mount.ts'], /export function mountShades\(target: Element, props: ShadesProps\): \(\) => Promise<void>/)
  assert.match(sources['shades.ts'], /^import type \{[^}]+\} from '..\/..\/src\/core\/session.ts'$/m)
  assert.deepEqual(IDS, ['kitchen-tilt', 'kitchen-open', 'kitchen-close', 'dining-tilt', 'dining-open', 'dining-close', 'one-open', 'one-close', 'two-open', 'two-close'])

  const component = sources['Shades.svelte']
  for (const hook of ['data-testid="{unit}-status"', 'data-status={shade.status}', 'data-testid={button.id}', 'disabled={!shade.enabled.includes(button.id)}']) {
    assert.ok(component.includes(hook), hook)
  }
  assert.equal(component.match(/onclick=/g)?.length, 1, 'one handler, and it only presses the button it is on')
  const { warnings, css } = compile(component, { filename: 'Shades.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  const app = readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8')
  const roles = [...(css?.code ?? '').matchAll(/var\((--[a-z-]+)\)/g)].map((match) => match[1])
  assert.ok(roles.length > 10)
  for (const role of roles) assert.ok(app.includes(`${role}:`), `${role} is a theme role`)
  assert.doesNotMatch(css?.code ?? '', /#[0-9a-f]{3,8}\b|rgb|hsl|oklch|color-mix|var\([^)]*,|transition|animation/i)

  const src = new URL('../src/', import.meta.url)
  for (const entry of readdirSync(src, { recursive: true, withFileTypes: true }).filter((item) => item.isFile())) {
    const text = readFileSync(new URL(`${entry.parentPath}/${entry.name}`, 'file://'), 'utf8')
    assert.doesNotMatch(text, /tests\/|mountShades|createShades/, `${entry.name} does not reach into the tests`)
  }
})

test('an old failure is cleared by a new observation of that shade', () => {
  const { shades, diff, result, see } = rig()
  shades.press('two-open')
  result('r3', 'error')
  assert.equal(see('two')[0], 'fault')
  diff(1, { two: { state: 'opening' } })
  diff(2, { two: { state: 'open' } })
  assert.deepEqual(see('two'), ['ready', 'Open', '', 'two-close'])
})

test('leaving the shade view hides pending feedback without abandoning a command', () => {
  const { session, shades, commands, see } = rig()
  shades.press('one-close')
  session.setView('home')
  assert.deepEqual(see('one'), ['missing', 'Unavailable', '', ''])
  assert.deepEqual(read(session.state).pendingActions, ['one.set'])
  assert.equal(commands().length, 1)
})
