import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readView } from '../src/core/view-model.ts'
import { planRoom } from '../src/core/room-plan.ts'
import { roomFacts, roomLayout } from '../src/core/room-sections.ts'
import { resolveRoomPreference, roomSections, toggleRoomEntry, toggleRoomSummary } from '../src/core/room-order.ts'

const room = 'rooms/kitchen-dining'
const light = { group: 'lights', label: 'Pendant', kind: 'light', state: 'on', attributes: {} }

test('source order and headings take precedence over key and domain, leaving helpers in Arrange', () => {
  const sections = roomLayout(readView(room, {
    a: { ...light, roomOrder: 4, roomSection: 'Dining' },
    b: { ...light, roomOrder: 2, roomSection: 'Kitchen' },
    c: { ...light, roomOrder: 1, roomSection: '' },
    d: { ...light, roomOrder: 3, roomSection: 'Kitchen', group: 'fans', kind: 'fan' },
    e: { ...light, group: 'sensors', kind: 'sensor', glanceLabel: 'Meter', glanceOrder: 1 },
    f: { ...light, group: 'scenes', kind: 'scene' },
  }))
  const layout = roomSections(sections, resolveRoomPreference(room, sections, null))
  assert.deepEqual(layout.map(s => [s.label, s.entries.map(e => e.key)]), [
    ['Overview', ['c']], ['Kitchen', ['b', 'd']], ['Dining', ['a']],
  ])
  assert.deepEqual(sections.slice(3).map(s => s.hiddenByDefault), [['e'], ['f']])
})

test('the header keeps the words of a hidden tile, and each can be left out by itself', () => {
  const view = readView(room, {
    a: { ...light, roomOrder: 1, roomSection: 'Kitchen', glanceLabel: 'Pendant', glanceOrder: 2 },
    b: { ...light, roomOrder: 2, roomSection: 'Kitchen' },
    c: { ...light, group: 'sensors', kind: 'sensor', glanceLabel: 'Meter', glanceOrder: 1 },
  })
  const sections = roomLayout(view)
  assert.deepEqual(sections.map(s => s.summaryKeys), [['a'], ['c']])
  const hidden = toggleRoomEntry(room, sections, resolveRoomPreference(room, sections, null), 'a')
  assert.deepEqual(hidden.hidden, ['a', 'c'])
  assert.deepEqual(roomFacts(view.entries, hidden.muted).map(e => e.key), ['a', 'c'])
  const muted = toggleRoomSummary(room, sections, hidden, 'a')
  assert.deepEqual([muted.hidden, muted.muted], [['a', 'c'], ['a']])
  assert.deepEqual(roomFacts(view.entries, muted.muted).map(e => e.key), ['c'])
})

test('only granted scenes gain default visibility, preserving saved order and hidden choices', () => {
  const scene = { group: 'scenes', kind: 'scene', state: null, unknown: true, attributes: {} }
  const view = readView(room, {
    a: { ...light, roomOrder: 1, roomSection: 'Kitchen' },
    b: { ...scene, label: 'Open shades' },
    c: { ...scene, label: 'Close shades' },
    d: { ...scene, label: 'Tilt shades' },
  })
  const sections = roomLayout(view, ['b.activate', 'c.set', 'd.activate'])
  const defaults = resolveRoomPreference(room, sections, null)
  assert.deepEqual(defaults.hidden, ['c'])
  assert.deepEqual(roomSections(sections, defaults).map(s => [s.id, s.entries.map(e => e.key)]),
    [['area0', ['a']], ['scenes', ['b', 'd']]])
  const saved = { ...defaults, order: ['d', 'c', 'b', 'a'], hidden: ['b'] }
  assert.deepEqual(resolveRoomPreference(room, sections, saved), saved)
  assert.deepEqual(resolveRoomPreference(room, roomLayout(view), saved), saved)
  assert.deepEqual(resolveRoomPreference(room, roomLayout(view), null).hidden, ['b', 'c', 'd'])
})

// The gateway sends a place on a card whole and to rooms alone: its test_home_wire.py holds that contract.
test('a room for which the gateway names no place has a heading for each kind and hides nothing', () => {
  const plain = { ...light, roomOrder: undefined, roomSection: undefined }
  const view = readView(room, { a: { ...plain, group: 'sensors', kind: 'sensor' }, b: plain, c: { ...plain, group: 'scenes', kind: 'scene' }, d: { ...plain } })
  const sections = roomLayout(view)
  assert.deepEqual(sections.map(s => [s.id, s.label, s.entries.map(e => e.key)]), [['lights', 'Lights', ['b', 'd']], ['sensors', 'Sensors', ['a']], ['scenes', 'Scenes', ['c']]])
  assert.ok(sections.every(s => !s.hiddenByDefault?.length))
  // Every kind keeps the heading that opens all of it, also when it is the only one, and the order it was given in Arrange.
  for (const shown of [sections, [...sections].reverse(), ...sections.map(s => [s])]) {
    const { bands } = planRoom('front-yard', shown, 700, () => false)
    assert.deepEqual(bands.map(([[bank]]) => [bank.section.id, bank.headed]), shown.map(s => [s.id, true]))
  }
})

test('outdoor map positions, independent of opaque key order, lead the default list', () => {
  const view = readView('rooms/front-yard', { a: { ...light, yard: 2 }, b: { ...light, yard: 1 } })
  assert.deepEqual(roomLayout(view)[0].entries.map(e => e.key), ['b', 'a'])
  assert.deepEqual(view.entries.map(e => e.key), ['a', 'b'])
})
