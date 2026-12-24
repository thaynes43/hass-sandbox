import assert from 'node:assert/strict'
import { test } from 'node:test'
import { bindRoom } from '../src/core/device-controls.ts'
import { supportsAction } from '../src/core/commands.ts'
import { deviceKeys, tall, type KeyRow } from '../src/core/device-keys.ts'
import type { Model } from '../src/core/protocol.ts'
import type { SessionState } from '../src/core/session.ts'
import { readView } from '../src/core/view-model.ts'

// The keys that the gateway describes, against what this display may press. Every name is made up.

let count = 0
function device(keys: KeyRow[] | undefined, ops: string[], view = 'rooms/kitchen-dining') {
  const key = 'item_' + (++count).toString(16).padStart(24, '0')
  const calls: [string, Model][] = []
  const binding = bindRoom(view, (id, args) => { calls.push([id.slice(key.length + 1), args]); return 'sent' }, true)
  /** `undefined` is a device that does not answer, `null` one that answers and offers no keys. */
  const at = (keys: KeyRow[] | null | undefined, patch: Record<string, unknown> = {}, picked?: Record<string, string>) => {
    const model: Model = { [key]: { label: 'Fixture', group: view === 'home' ? 'music' : 'media', kind: 'media_player', state: keys === undefined ? null : 'playing', attributes: {}, ...(keys && { details: { keys } }) } }
    const [entry] = readView(view, model).entries
    const session = { phase: 'live', requestedViewId: view, viewId: view, epoch: 3, seq: 0, model, display: model, available: true, stale: false, denied: false,
      controlsEnabled: true, pendingActions: [], feedback: null, ...patch } as unknown as SessionState
    return { entry, ...deviceKeys(binding.update(session, [entry], ops.map(op => `${key}.${op}`)), entry, picked) }
  }
  const ready = ({ rows }: ReturnType<typeof at>) => rows.flatMap(row => row.all.filter(([, , more]) => !more?.off).map(([value]) => value))
  return { key, calls, at, ready, first: at(keys) }
}
const MUTE: KeyRow = { all: [['key_mute', 'Mute', { with: { on: true }, on: false }], ['key_next', 'Next'], ['key_off', 'Turn off', { off: true }]] }
const SOURCE: KeyRow = { op: 'key_source', now: 'Radio', all: [['Radio', 'Radio', { with: { at: 0 } }], ['Disc', 'Disc', { with: { at: 1 } }]] }

test('a key needs the gateway\'s word for it and its own grant, and Home has none', () => {
  const some = device([MUTE, SOURCE], ['key_mute', 'key_off'])
  assert.deepEqual(some.first.rows.map(row => row.all.map(([value]) => value)), [['key_mute', 'key_off']])
  assert.deepEqual(some.ready(some.first), ['key_mute'], 'what the gateway greys stays grey')
  assert.deepEqual(device([MUTE], []).first.rows, [])
  assert.deepEqual(device([MUTE], ['key_mute'], 'home').first.rows, [])
  assert.deepEqual(device(undefined, ['key_mute']).first.rows, [])
})

test('described keys belong to a room\'s lights, fans, shades and players, and to nothing on Home', () => {
  const allowed = ['home', 'rooms/entrance', 'rooms/driveway-garage'].flatMap(view =>
    ([['light', 'lights'], ['fan', 'fans'], ['cover', 'covers'], ['cover', 'garage'], ['media_player', 'media'], ['media_player', 'music'],
      ['lock', 'locks'], ['lock', 'doors'], ['climate', 'climate'], ['switch', 'switches']] as const)
      .filter(([kind, group]) => supportsAction(view, kind, group, 'key_next')).map(([, group]) => `${view} ${group}`))
  const room = ['lights', 'fans', 'covers', 'media']
  assert.deepEqual(allowed, ['rooms/entrance', 'rooms/driveway-garage'].flatMap(view => room.map(group => `${view} ${group}`)))
})

test('a key sends its own arguments, and the choice that is already so sends nothing', () => {
  const { calls, first } = device([MUTE, SOURCE], ['key_mute', 'key_next', 'key_source'])
  const [mute, source] = first.rows
  first.press(mute, 'key_mute', mute.all[0][2])
  first.press(mute, 'key_next', undefined)
  first.press(source, 'Radio', source.all[0][2])
  first.press(source, 'Disc', source.all[1][2])
  assert.deepEqual(calls, [['key_mute', { on: true }], ['key_next', {}], ['key_source', { at: 1 }]])
})

test('a press keeps the meaning it had under the finger when a newer reading comes first', () => {
  const { calls, first, at } = device([MUTE], ['key_mute'])
  const [row] = first.rows
  const later = at([{ all: [['key_mute', 'Mute', { with: { on: false }, on: true }]] }])
  later.press(row, 'key_mute', row.all[0][2])
  assert.deepEqual(calls, [['key_mute', { on: true }]], 'and the gateway refuses it when that is no longer so')
})

test('one command at a time: the asked key says so, and the others wait', () => {
  const { key, at, ready } = device([MUTE, SOURCE], ['key_mute', 'key_next', 'key_source'])
  const busy = at([MUTE, SOURCE], { pendingActions: [`${key}.key_next`] })
  assert.deepEqual([busy.asked, ready(busy)], [{ key_next: 'key_next' }, []])
  assert.deepEqual(at([SOURCE], { pendingActions: [`${key}.key_source`] }, { key_source: 'Disc' }).asked, { key_source: 'Disc' })
  assert.equal(at([MUTE], { feedback: { actionId: `${key}.key_next`, reason: 'rejected' } }).note, 'Changed meanwhile · Try again')
})

test('a device that does not answer keeps its keys, grey, and they send nothing', () => {
  const { at, ready, calls } = device([{ ...MUTE, tile: true }], ['key_mute', 'key_next'])
  const gone = at(undefined)
  assert.deepEqual([gone.rows[0].all.length, ready(gone), tall(gone.entry)], [2, [], true])
  assert.deepEqual(calls, [])
  assert.equal(tall(device([MUTE], ['key_mute']).first.entry), false)
  // It answers again and has none any more.
  const none = at(null)
  assert.deepEqual([none.rows, tall(none.entry), at(undefined).rows], [[], false, []])
})
