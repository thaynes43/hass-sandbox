import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { accessSheet, accessView, surface, doorTime } from '../src/core/access-sheet.ts'
import { ACCESS_ORDER, garageName, type AccessStatus } from '../src/core/access-view.ts'
import { planCard } from '../src/core/card.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { describe, readView, type AttributeValue, type Entry, type EntryCache } from '../src/core/view-model.ts'

// Read-only garage and locks detail (OP1167). Every key, label, kind and state below is made up.
const NOW = new Date(2031, 4, 6, 9, 30).getTime()

type Raw = { label: string; group: string; kind: string; state: string | null; attributes: Record<string, AttributeValue>; pending?: unknown }

function raw(kind: string, state: string | null, attributes: Record<string, AttributeValue> = {}, group = 'locks', label = 'Sample'): Raw {
  return { label, group, kind, state, attributes }
}

function entriesOf(model: Record<string, Raw>, group: string, cache?: EntryCache): readonly Entry[] {
  const view = readView('home', model, cache)
  assert.equal(view.skipped, 0)
  return view.byGroup[group] ?? []
}

function one(kind: string, state: string | null, attributes: Record<string, AttributeValue> = {}) {
  const view = accessView(entriesOf({ a01: raw(kind, state, attributes) }, 'locks'), NOW)
  assert.equal(view.tiles.length, 1)
  return view.tiles[0]
}

function statuses(view: ReturnType<typeof accessView>): Record<string, AccessStatus | null> {
  return Object.fromEntries(view.tiles.map((tile) => [tile.entry.key, tile.status]))
}

test('Home and room values agree with the garage and lock detail state table', () => {
  const cases: [string, string | null, Record<string, AttributeValue>, string, string][] = [
    ['cover', 'Closed', { device_class: 'garage', current_position: 0 }, 'garage', 'Unknown'],
    ['cover', 'closed', { device_class: 'garage' }, 'garage', 'Closed'],
    ['cover', 'opening', { device_class: 'garage' }, 'garage', 'Opening'],
    ['cover', 'closing', { device_class: 'garage' }, 'garage', 'Closing'],
    ['lock', 'locked', {}, 'locks', 'Locked'],
    ['lock', 'unlocked', {}, 'locks', 'Unlocked'],
    ['lock', 'jammed', {}, 'locks', 'Jammed'],
    ['lock', 'unknown', {}, 'locks', 'Unknown'],
    ['lock', 'stale', {}, 'locks', 'Unknown'],
    ['lock', 'locked ', {}, 'locks', 'Unknown'],
    ['lock', null, {}, 'locks', 'Unavailable'],
    ['binary_sensor', 'off', { device_class: 'door' }, 'locks', 'Closed'],
    ['binary_sensor', 'OFF', { device_class: 'door' }, 'locks', 'Unknown'],
    ['binary_sensor', 'on', { device_class: 'lock' }, 'locks', 'Unlocked'],
  ]
  for (const [kind, state, attributes, group, value] of cases) {
    const home = entriesOf({ sample: raw(kind, state, attributes, group) }, group)
    const plan = planCard(home, 2, 32)
    const [room] = readView('rooms/driveway-garage', {
      sample: raw(kind, state, attributes, kind === 'cover' ? 'covers' : 'doors'),
    }).entries
    assert.equal(describe(plan.rows[0].entry, NOW).value, value, `Home ${kind} ${state}`)
    assert.equal(describe(room, NOW).value, value, `Room ${kind} ${state}`)
    assert.equal(accessView(home, NOW).tiles[0].value, value, `Detail ${kind} ${state}`)
  }
})

test('a compact access card shows the most urgent typed reading before an all-clear helper', () => {
  const entries = entriesOf({
    a01: raw('input_text', 'All doors locked'),
    a02: raw('lock', 'locked'),
    a03: raw('lock', 'Locked'),
    a04: raw('lock', 'opening'),
    a05: raw('lock', 'unlocked'),
    a06: raw('lock', 'jammed'),
  }, 'locks')
  const plan = planCard(entries, 2, 32)
  assert.deepEqual([plan.rows.map(({ entry }) => entry.key), plan.hidden, plan.hiddenAttention], [['a06'], 5, 3])
  const roomy = planCard(entries, 8, 32)
  assert.deepEqual(roomy.rows.map(({ entry }) => entry.key), ['a06', 'a05', 'a04', 'a03', 'a02'])
  assert.deepEqual([roomy.hidden, roomy.hiddenAttention], [1, undefined])
  const sheet = accessView(entries, NOW)
  assert.deepEqual(sheet.counts.map(({ status }) => status), ['jammed', 'unlocked', 'moving', 'unknown', 'locked'])
  assert.deepEqual(sheet.tiles.slice(0, 4).map(({ entry }) => entry.key), ['a06', 'a05', 'a04', 'a03'])
  assert.equal(sheet.tiles.at(-1)?.value, 'All doors locked')
  assert.equal(sheet.tiles.at(-1)?.note, true)
})

test('a compact garage card promotes a moving or unknown door and reorders when it recovers', () => {
  const model = {
    a01: raw('cover', 'closed', { device_class: 'garage' }, 'garage'),
    a02: raw('cover', 'Closed', { device_class: 'garage' }, 'garage'),
    a03: raw('cover', 'opening', { device_class: 'garage' }, 'garage'),
  }
  const compact = (current: typeof model) => planCard(entriesOf(current, 'garage'), 2, 32)
  let plan = compact(model)
  assert.deepEqual([plan.rows[0].entry.key, plan.hidden, plan.hiddenAttention], ['a03', 2, 1])
  assert.equal(describe(plan.rows[0].entry, NOW).value, 'Opening')

  const closed = { ...model.a03, state: 'closed' }
  plan = compact({ ...model, a03: closed })
  assert.deepEqual([plan.rows[0].entry.key, plan.hidden, plan.hiddenAttention], ['a02', 2, undefined])
  assert.equal(describe(plan.rows[0].entry, NOW).value, 'Unknown')

  plan = compact({ ...model, a02: closed, a03: closed })
  assert.deepEqual([plan.rows[0].entry.key, plan.hidden, plan.hiddenAttention], ['a01', 2, undefined])
  assert.equal(describe(plan.rows[0].entry, NOW).value, 'Closed')
})

test('a lock reads each explicit state as its own status and word', () => {
  const expected: [state: string, status: AccessStatus, value: string, flag: string, tone: string][] = [
    ['locked', 'locked', 'Locked', '', 'idle'],
    ['unlocked', 'unlocked', 'Unlocked', 'warn', 'idle'],
    ['jammed', 'jammed', 'Jammed', 'fail', 'idle'],
    ['open', 'open', 'Open', 'warn', 'idle'],
    ['locking', 'moving', 'Locking', 'warn', 'idle'],
    ['unlocking', 'moving', 'Unlocking', 'warn', 'idle'],
    ['opening', 'moving', 'Opening', 'warn', 'idle'],
    ['unavailable', 'unavailable', 'Unavailable', '', 'na'],
    ['unknown', 'unknown', 'Unknown', '', 'na'],
  ]
  for (const [state, status, value, flag, tone] of expected) {
    const tile = one('lock', state)
    assert.deepEqual([tile.status, tile.value, tile.flag, tile.tone], [status, value, flag, tone], state)
    assert.deepEqual(tile.lines, ['Lock'], state)
  }
  // The words are all different, so no two statuses read alike.
  assert.equal(new Set(expected.map(([, , value]) => value)).size, expected.length)
})

test('a cover and a door or lock sensor are read by kind, device class and state', () => {
  const cases: [kind: string, state: string, cls: string | null, status: AccessStatus, value: string, what: string][] = [
    ['cover', 'open', 'garage', 'open', 'Open', 'Garage door'],
    ['cover', 'closed', 'garage', 'closed', 'Closed', 'Garage door'],
    ['cover', 'opening', 'garage', 'moving', 'Opening', 'Garage door'],
    ['cover', 'closing', null, 'moving', 'Closing', 'Cover'],
    ['binary_sensor', 'on', 'door', 'open', 'Open', 'Door sensor'],
    ['binary_sensor', 'off', 'door', 'closed', 'Closed', 'Door sensor'],
    ['binary_sensor', 'on', 'garage_door', 'open', 'Open', 'Garage door sensor'],
    ['binary_sensor', 'off', 'window', 'closed', 'Closed', 'Window sensor'],
    ['binary_sensor', 'on', 'opening', 'open', 'Open', 'Opening sensor'],
    ['binary_sensor', 'on', 'lock', 'unlocked', 'Unlocked', 'Lock sensor'],
    ['binary_sensor', 'off', 'lock', 'locked', 'Locked', 'Lock sensor'],
  ]
  for (const [kind, state, cls, status, value, what] of cases) {
    const tile = one(kind, state, cls === null ? {} : { device_class: cls })
    assert.deepEqual([tile.status, tile.value, tile.lines[0]], [status, value, what], `${kind} ${state} ${cls}`)
  }
  // A cover's reported position stays with it.
  assert.deepEqual(one('cover', 'open', { device_class: 'garage', current_position: 40 }).lines, ['Garage door', '40%'])
})

test('a missing, unread or unrecognized state is never locked or closed', () => {
  for (const kind of ['lock', 'cover', 'binary_sensor']) {
    const attributes: Record<string, AttributeValue> = kind === 'binary_sensor' ? { device_class: 'door' } : {}
    assert.equal(one(kind, null, attributes).status, 'unavailable', kind)
    assert.equal(one(kind, null, attributes).value, 'Unavailable', kind)
    assert.equal(one(kind, 'unavailable', attributes).status, 'unavailable', kind)
    for (const state of ['unknown', '', '   ', 'stopped', 'LOCKED', 'Closed', 'off ', '0', 'constructor', '__proto__', 'toString']) {
      const tile = one(kind, state, attributes)
      assert.equal(tile.status, 'unknown', `${kind} ${JSON.stringify(state)}`)
      assert.equal(tile.tone, 'na')
      assert.equal(tile.flag, '')
      assert.equal(tile.value, 'Unknown')
    }
  }
  assert.equal(one('lock', '  ').value, 'Unknown')
  // Lock states do not carry over to a cover, nor on and off to a lock.
  assert.equal(one('cover', 'locked').status, 'unknown')
  assert.equal(one('cover', 'jammed').status, 'unknown')
  assert.equal(one('lock', 'off').status, 'unknown')
  assert.equal(one('lock', 'closed').status, 'unknown')
})

test('nothing is inferred from a key, label, group or position', () => {
  const model = {
    locked_closed: raw('lock', 'jammed', {}, 'locks', 'Locked and closed'),
    garage_door: raw('sensor', 'closed', {}, 'locks', 'Garage door lock'),
    front_lock: raw('binary_sensor', 'off', {}, 'locks', 'Front door lock'),
    door_motion: raw('binary_sensor', 'off', { device_class: 'motion' }, 'locks', 'Door'),
    lock_switch: raw('switch', 'off', {}, 'locks', 'Lock'),
  }
  const view = accessView(entriesOf(model, 'locks'), NOW)
  assert.deepEqual(statuses(view), {
    locked_closed: 'jammed', door_motion: null, front_lock: null, garage_door: null, lock_switch: null,
  })
  assert.deepEqual(view.counts.map(({ text }) => text), ['1 jammed'])
  // The same readings give the same statuses in either group, under other keys and labels.
  const moved = accessView(entriesOf({
    z1: raw('lock', 'jammed', {}, 'garage', 'A'),
    z2: raw('sensor', 'closed', {}, 'garage', 'B'),
  }, 'garage'), NOW)
  assert.deepEqual(statuses(moved), { z1: 'jammed', z2: null })
})

test('a mixed group counts every typed entry once, most urgent first, and claims no all-clear', () => {
  const model = {
    a01: raw('lock', 'locked', {}, 'locks', 'First'),
    a02: raw('lock', 'jammed', {}, 'locks', 'Second'),
    a03: raw('lock', 'unlocked', {}, 'locks', 'Third'),
    a04: raw('lock', null, {}, 'locks', 'Fourth'),
    a05: raw('lock', 'unknown', {}, 'locks', 'Fifth'),
    a06: raw('lock', 'unlocking', {}, 'locks', 'Sixth'),
    a07: raw('binary_sensor', 'on', { device_class: 'door' }, 'locks', 'Seventh'),
    a08: raw('binary_sensor', 'off', { device_class: 'door' }, 'locks', 'Eighth'),
    a09: raw('lock', 'locked', {}, 'locks', 'Ninth'),
    a10: raw('input_text', '  2 of 5 made_up summary\nsecond line ', {}, 'locks', 'Summary'),
    a11: raw('input_select', 'made_up_choice', {}, 'locks', 'Choice'),
    a12: raw('binary_sensor', 'on', { device_class: 'problem' }, 'locks', 'Twelfth'),
    a13: { ...raw('lock', 'locked', {}, 'locks', 'Thirteenth'), pending: 'error' },
  }
  const entries = entriesOf(model, 'locks')
  const view = accessView(entries, NOW)
  assert.deepEqual(view.counts.map(({ text, flag }) => [text, flag]), [
    ['1 jammed', 'fail'],
    ['1 failed', 'fail'],
    ['1 unlocked', 'warn'],
    ['1 open', 'warn'],
    ['1 moving', 'warn'],
    ['1 unavailable', 'quiet'],
    ['1 unknown', 'quiet'],
    ['2 locked', ''],
    ['1 closed', ''],
  ])
  assert.deepEqual(view.counts.map(({ status }) => status), ACCESS_ORDER.map(([status]) => status))
  const typed = view.tiles.filter((tile) => tile.status !== null)
  assert.equal(view.counts.reduce((sum, { count }) => sum + count, 0), typed.length)
  // Each exception leads the clear readings and the helpers.
  assert.deepEqual(view.tiles.map((tile) => tile.entry.key), [
    'a02', 'a13', 'a03', 'a07', 'a06', 'a04', 'a05', 'a01', 'a08', 'a09', 'a10', 'a11', 'a12',
  ])
  // Reported helpers keep their own words, readings and attributes.
  const [summary, choice, problem] = view.tiles.slice(10)
  assert.deepEqual([summary.value, summary.note, summary.status], ['2 of 5 made_up summary\nsecond line', true, null])
  assert.deepEqual([choice.value, choice.note, choice.flag], [describe(entries[10], NOW).value, false, ''])
  assert.deepEqual([problem.value, problem.tone, problem.status], ['Problem', 'on', null])
  for (const tile of view.tiles) {
    assert.equal(tile.entry, entries.find(({ key }) => key === tile.entry.key))
    assert.deepEqual(tile.rows, attributeRows(tile.entry, NOW))
  }
  // No count or tile says more than the states reported.
  const said = [...view.counts.map(({ text }) => text), ...view.tiles.flatMap((tile) => [tile.value, ...tile.lines])].join(' | ')
  assert.doesNotMatch(said, /\b(all|secure|safe|ok|clear|none|no )\b/i)
})

test('a fully locked or closed group is counted, and one unread entry stays in the count', () => {
  const locked = { a1: raw('lock', 'locked'), a2: raw('lock', 'locked'), a3: raw('binary_sensor', 'off', { device_class: 'door' }) }
  assert.deepEqual(accessView(entriesOf(locked, 'locks'), NOW).counts.map(({ text }) => text), ['2 locked', '1 closed'])
  for (const state of [null, 'unavailable', 'unknown', '']) {
    const view = accessView(entriesOf({ ...locked, a2: raw('lock', state) }, 'locks'), NOW)
    assert.deepEqual(
      view.counts.map(({ text }) => text),
      [state === null || state === 'unavailable' ? '1 unavailable' : '1 unknown', '1 locked', '1 closed'],
      String(state),
    )
  }
})

test('mixed updates follow each reported state, with reversals and nothing held over', () => {
  const cache: EntryCache = new WeakMap()
  let model: Record<string, Raw> = {
    g1: raw('cover', 'closed', { device_class: 'garage', current_position: 0 }, 'garage', 'North'),
    g2: raw('cover', 'open', { device_class: 'garage' }, 'garage', 'South'),
    g3: raw('binary_sensor', 'off', { device_class: 'garage_door' }, 'garage', 'Side'),
    g4: raw('lock', 'locked', {}, 'garage', 'Entry'),
    g5: raw('sensor', '12', { unit_of_measurement: 'made_up' }, 'garage', 'Count'),
  }
  const step = (changes: Record<string, Raw>, removed: string[] = []) => {
    model = { ...model, ...changes }
    for (const key of removed) delete model[key]
    return accessView(entriesOf(model, 'garage', cache), NOW)
  }
  const texts = (view: ReturnType<typeof accessView>) => view.counts.map(({ text }) => text)
  let view = step({})
  assert.deepEqual(texts(view), ['1 open', '1 locked', '2 closed'])
  assert.deepEqual(view.tiles.map((tile) => tile.entry.key), ['g2', 'g1', 'g3', 'g4', 'g5'])

  // One door starts to open while another starts to close.
  view = step({
    g1: raw('cover', 'opening', { device_class: 'garage', current_position: 10 }, 'garage', 'North'),
    g2: raw('cover', 'closing', { device_class: 'garage' }, 'garage', 'South'),
  })
  assert.deepEqual(texts(view), ['2 moving', '1 locked', '1 closed'])
  assert.deepEqual(view.tiles.slice(0, 2).map((tile) => [tile.value, tile.flag]), [['Opening', 'warn'], ['Closing', 'warn']])
  assert.deepEqual(view.tiles[0].lines, ['Garage door', '10%'])

  // The closing door reverses, and the lock jams in the same update.
  view = step({
    g2: raw('cover', 'opening', { device_class: 'garage' }, 'garage', 'South'),
    g4: raw('lock', 'jammed', {}, 'garage', 'Entry'),
  })
  assert.deepEqual(texts(view), ['1 jammed', '2 moving', '1 closed'])
  assert.deepEqual(view.tiles.slice(0, 3).map((tile) => [tile.entry.key, tile.value, tile.flag]), [
    ['g4', 'Jammed', 'fail'], ['g1', 'Opening', 'warn'], ['g2', 'Opening', 'warn'],
  ])

  // The reversed door ends open, the first is lost, the sensor trips and the lock recovers.
  view = step({
    g1: raw('cover', 'unavailable', { device_class: 'garage' }, 'garage', 'North'),
    g2: raw('cover', 'open', { device_class: 'garage' }, 'garage', 'South'),
    g3: raw('binary_sensor', 'on', { device_class: 'garage_door' }, 'garage', 'Side'),
    g4: raw('lock', 'locked', {}, 'garage', 'Entry'),
  })
  assert.deepEqual(texts(view), ['2 open', '1 unavailable', '1 locked'])
  assert.deepEqual(view.tiles[2].lines, ['Garage door'])
  assert.deepEqual(view.tiles.map((tile) => tile.entry.key), ['g2', 'g3', 'g1', 'g4', 'g5'])

  // A state that is not sent, an entry that is removed and a helper that changes.
  view = step({
    g2: raw('cover', null, { device_class: 'garage' }, 'garage', 'South'),
    g5: raw('sensor', '13', { unit_of_measurement: 'made_up' }, 'garage', 'Count'),
  }, ['g3'])
  assert.deepEqual(texts(view), ['2 unavailable', '1 locked'])
  assert.deepEqual(view.tiles.map((tile) => [tile.entry.key, tile.value]), [
    ['g1', 'Unavailable'], ['g2', 'Unavailable'], ['g4', 'Locked'], ['g5', '13 made_up'],
  ])

  // Everything typed goes away: no count is left behind.
  view = step({}, ['g1', 'g2', 'g4'])
  assert.deepEqual(view.counts, [])
  assert.deepEqual(view.tiles.map((tile) => tile.entry.key), ['g5'])
  assert.deepEqual(accessView(entriesOf({}, 'garage', cache), NOW), { tiles: [], counts: [] })
})

test('a sensor-only group has no counts and reads each entry under its own heading', () => {
  const model = {
    s1: raw('sensor', '21.5', { unit_of_measurement: '°C', device_class: 'temperature' }, 'garage', 'One'),
    s2: raw('sensor', '', {}, 'garage', 'Two'),
    s3: raw('sensor', '   ', { unit_of_measurement: 'made_up' }, 'garage', 'Three'),
    s4: raw('sensor', null, {}, 'garage', 'Four'),
    s5: raw('sensor', 'unknown', {}, 'garage', 'Five'),
    s6: raw('sensor', 'made_up_state', {}, 'garage', 'Six'),
    s7: raw('input_text', '', {}, 'garage', 'Seven'),
    s8: raw('input_text', 'unavailable', {}, 'garage', 'Eight'),
  }
  const entries = entriesOf(model, 'garage')
  const view = accessView(entries, NOW)
  assert.deepEqual(view.counts, [])
  assert.deepEqual(view.tiles.map((tile) => [tile.entry.label, tile.value, tile.tone, tile.note]), [
    ['One', '21.5°C', 'idle', false],
    ['Two', 'Nothing reported', 'na', false],
    ['Three', 'Nothing reported', 'na', false],
    ['Four', 'Unavailable', 'na', false],
    ['Five', 'Unknown', 'na', false],
    ['Six', 'Made up state', 'on', false],
    ['Seven', 'Nothing reported', 'na', false],
    ['Eight', 'Unavailable', 'na', false],
  ])
  for (const [index, tile] of view.tiles.entries()) {
    const reading = describe(entries[index], NOW)
    assert.deepEqual([tile.status, tile.flag], [null, ''])
    // Every reading with something to read is the one the generic detail gives.
    if ((entries[index].state ?? 'x').trim() !== '') assert.deepEqual([tile.value, tile.tone], [reading.value, reading.tone])
    assert.deepEqual(tile.rows, attributeRows(entries[index], NOW))
  }
  assert.deepEqual(view.tiles[0].rows, [['Unit', '°C'], ['Type', 'Temperature']])
})

test('the reading is a pure function of the entries: no clock, stable priority ties, input unchanged', () => {
  const entries = entriesOf({ a1: raw('lock', 'unlocked'), a2: raw('sensor', '4'), a3: raw('cover', 'closing') }, 'locks')
  const before = JSON.stringify(entries)
  const first = accessView(entries, NOW)
  assert.deepEqual(accessView(entries, NOW + 86_400_000), first)
  assert.deepEqual(first.tiles.map((tile) => tile.entry.key), ['a1', 'a3', 'a2'])
  assert.equal(JSON.stringify(entries), before)
})

test('the component delegates entry commands only under the control gate and marks every reading', () => {
  const source = readFileSync(new URL('../src/views/AccessDetail.svelte', import.meta.url), 'utf8')
  const view = ['access-view.ts', 'access-sheet.ts']
    .map((file) => readFileSync(new URL(`../src/core/${file}`, import.meta.url), 'utf8')).join('\n')
  assert.match(source, /data-testid="access-detail"/)
  assert.match(source, /data-testid="detail-\{tile\.entry\.key\}"/)
  assert.match(source, /<h2>\{tile\.entry\.label\}<\/h2>/)
  assert.match(source, /\{#if tile\.note\}<p class="muted">Reported note<\/p>/)
  assert.match(source, /entries: readonly Entry\[\]; now: number; group: 'garage' \| 'locks'/)
  // A small scoped visual treatment can use only local, theme-aware styles.
  const styles = [...source.matchAll(/<style>([\s\S]*?)<\/style>/g)]
  assert.ok(styles.length <= 1)
  assert.doesNotMatch(styles[0]?.[1] ?? '', /:global|@import|url\(|@keyframes|animation:|#[0-9a-f]{3,8}\b/i)
  // The shell scopes the preview to its Home epoch. A sheet opened while the link was down takes that of the new one.
  // Commands are delegated only on the controls build.
  const parent = readFileSync(new URL('../src/views/Detail.svelte', import.meta.url), 'utf8')
  assert.match(parent, /<AccessDetail \{entries\} now=\{\$now\} group=\{homeGroup\} epoch=\{epoch \?\? \$live\.epoch\} \/>/)
  assert.ok(source.includes("{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && !adjustments && (tile.entry.kind === 'lock' || tile.entry.kind === 'cover')}"))
  assert.equal(source.match(/<EntryControls /g)?.length, 1)
  assert.match(source, /<EntryControls entry=\{tile.entry\} \/>\s*\{\/if\}/)
  assert.ok(source.includes("group === 'garage' && epoch && $view.viewId === 'home'"))
  assert.ok(source.includes('demand={cameraDemand([camera], $live, epoch, !$themeOpen)}'))
  assert.equal(source.match(/runtime\.ts/g)?.length, 1)
  assert.ok(source.includes("import { session, themeOpen, view } from '../shell/runtime.ts'"))
  // No direct control, link, picture, handler or inline style in the presentation component.
  assert.doesNotMatch(source, /<(?:button|a|input|select|textarea|form|img|video|iframe|canvas)\b|\son[a-z]+=|\bstyle[=:]|callService|cardRequest|\.command\(/i)
  // No timer, countdown, network or stored state in any of these files.
  for (const text of [source, view]) {
    assert.doesNotMatch(text, /setInterval|setTimeout|requestAnimationFrame|fetch\(|WebSocket|XMLHttpRequest|localStorage|Date\.now|new Date/)
  }
})

test('a lost contact stays in the totals even beside a locked door', () => {
  for (const unknown of [false, true]) {
    const entries = readView('home', {
      door: { ...raw('binary_sensor', null, { device_class: 'door' }), unknown },
      latch: raw('lock', 'locked'),
    }).byGroup.locks
    assert.deepEqual(accessView(entries, NOW).counts.map(({ text }) => text), [unknown ? '1 unknown' : '1 unavailable', '1 locked'])
  }
})

test('the complete entry group compares each lock to its own expected state and keeps the actual reading', () => {
  const model = {
    door1: raw('lock', 'locked'),
    door2: raw('lock', 'locked'),
    door3: raw('lock', 'locked'),
    door4: { ...raw('lock', 'unlocked', {}, 'locks', 'Studio'), expectUnlocked: true },
  }
  const summary = (overrides = {}) => accessView(entriesOf({ ...model, ...overrides }, 'locks'), NOW)
  const ok = summary()
  const expected = entriesOf(model, 'locks')
  assert.equal(planCard(expected, 1, 20).hiddenAttention, undefined)
  const unexpected = entriesOf({ ...model, door4: { ...model.door4, state: 'locked' } }, 'locks')
  assert.equal(planCard(unexpected, 1, 20).hiddenAttention, 1)
  assert.equal(planCard(unexpected, 2, 20).rows[0].entry.key, 'door4')
  assert.equal(ok.counts[0].text, 'All OK')
  assert.equal(ok.counts[0].entry, undefined)
  const last = ok.tiles.find(tile => tile.entry.key === 'door4')
  assert.equal(last?.value, 'Unlocked')
  assert.equal(last?.flag, '')
  assert.ok(last?.lines.includes('Normally unlocked'))

  for (const state of ['locked', 'unknown', null, 'unavailable', 'locking', 'unexpected', 'open', 'jammed']) {
    const issue = summary({ door4: { ...model.door4, state } })
    assert.equal(issue.counts[0].count, 1)
    assert.equal(issue.counts[0].entry?.label, 'Studio', 'one exception names itself on Home')
    // Only something a person must look at says "Check". A move and a fault say what they are.
    assert.equal(issue.counts[0].text, state === 'jammed' ? 'Studio: Jammed' : state === 'locking' ? 'Studio locking' : 'Check Studio')
    assert.equal(issue.tiles[0].entry.key, 'door4')
    assert.ok(issue.counts[0].flag)
  }
  const multiple = summary({ door1: raw('lock', 'unlocked'), door3: raw('lock', 'jammed') })
  assert.equal(multiple.tiles[0].status, 'jammed')
  assert.equal(multiple.counts[0].flag, 'fail')
  assert.equal(multiple.counts[0].count, 2)
  assert.equal(multiple.counts[0].entry, undefined)
  for (const state of ['on', null]) {
    assert.notEqual(summary({ contact: raw('binary_sensor', state, { device_class: 'door' }) }).counts[0].text, 'All OK')
  }
  assert.equal(summary({ door1: raw('lock', 'unlocked') }).counts[0].flag, 'warn')
  assert.equal(summary({ door1: { ...model.door1, expectUnlocked: true } }).counts[0].text, '1 unlocked')
  assert.equal(summary({ door4: { ...model.door4, expectUnlocked: 'true' } }).counts[0].text, '1 unlocked')
  assert.equal(summary({ door5: raw('lock', 'locked') }).counts[0].text, '1 unlocked')
  assert.equal(accessView(entriesOf({ door4: model.door4 }, 'locks'), NOW).counts[0].text, '1 unlocked')
})

test('garage buttons keep their display order as the second door starts and stops', () => {
  const at = new Date(NOW - 61 * 60_000).toISOString().replace('.000Z', 'Z')
  const cover = (name: string, state: string) =>
    raw('cover', state, { device_class: 'garage', last_changed: at }, 'garage', name)
  for (const state of ['closed', 'opening', 'open', 'closing', 'unavailable']) {
    const entries = entriesOf({ first: cover('East Garage Door', 'closed'), second: cover('West Garage Door', state) }, 'garage')
    const { tiles } = accessSheet(entries, NOW)
    assert.deepEqual(tiles.map(t => garageName(t.entry)), ['East', 'West'])
    assert.equal(tiles[1].entry.state, state)
    assert.equal(doorTime(tiles[0], NOW), 'since ' + tiles[0].rows.find(([key]) => key === 'Last changed')?.[1])
    if (state === 'open') {
      assert.equal(doorTime(tiles[1], NOW), 'for 1h 1m')
      assert.equal(doorTime(tiles[1], Date.parse(at) + 1000), 'for <1m')
      assert.equal(doorTime(tiles[1], Date.parse(at) - 1000), '')
    } else if (state !== 'closed') {
      assert.equal(doorTime(tiles[1], NOW), '')
    }
  }
  assert.equal(garageName(entriesOf({ door: cover('Garage Door', 'closed') }, 'garage')[0]), 'Garage Door')
})

test('the four-lock sheet puts controls first and keeps warnings and sensor states without helper cards', () => {
  const model = {
    contact: raw('binary_sensor', 'on', { device_class: 'door' }),
    a: raw('lock', 'locked'),
    b: raw('lock', 'locked'),
    c: raw('lock', 'jammed'),
    d: { ...raw('lock', 'unlocked'), expectUnlocked: true },
    helper: raw('input_text', 'All OK'),
    pending: raw('input_select', 'idle'),
  }
  const entries = entriesOf(model, 'locks')
  const { tiles, counts } = accessSheet(entries, NOW)
  assert.deepEqual(tiles.map(t => t.entry.key), ['a', 'b', 'c', 'd', 'contact'])
  assert.equal(tiles.at(-1)?.status, 'open')
  assert.equal(counts[0].text, 'Jammed +1')
  assert.equal(counts[0].count, 2)
  assert.equal(accessSheet(entries.filter(e => e.kind === 'input_text'), NOW).tiles[0].value, 'All OK')
})

// The wall's own request helper says "locking" or "unlocking" until the lock arrives, and "error" after a minute.
const HOUSE = {
  front: raw('lock', 'locked', {}, 'locks', 'Front'),
  side: raw('lock', 'locked', {}, 'locks', 'Side'),
  cellar: raw('lock', 'locked', {}, 'locks', 'Cellar'),
  mud: { ...raw('lock', 'unlocked', {}, 'locks', 'Mud'), expectUnlocked: true },
}
const house = (change: Partial<Record<keyof typeof HOUSE, object>>) => {
  const model = Object.fromEntries(Object.entries(HOUSE).map(([key, value]) => [key, { ...value, ...change[key as keyof typeof HOUSE] }]))
  const entries = entriesOf(model, 'locks')
  const { tiles, counts } = accessSheet(entries, NOW)
  const [{ flag, status, text, entry }] = counts
  // What the short Home card shows: the one lock and its reading, or what they add up to.
  return { tiles, flag, status, text, home: entry ? `${entry.label}: ${describe(entry, NOW).value}` : text }
}

test('a lock that was asked to move, or gave up, is never All OK', () => {
  assert.deepEqual([house({}).home, house({}).flag], ['All OK', ''])
  const cases: [change: Parameters<typeof house>[0], home: string, status: AccessStatus, flag: string][] = [
    [{ front: { pending: 'unlocking' } }, 'Front: Unlocking', 'moving', 'warn'],
    [{ mud: { pending: 'locking' } }, 'Mud: Locking', 'moving', 'warn'],
    [{ front: { pending: 'error' } }, 'Front: Error', 'failed', 'fail'],
    [{ mud: { pending: 'error' } }, 'Mud: Error', 'failed', 'fail'],
    [{ side: { state: 'jammed' } }, 'Side: Jammed', 'jammed', 'fail'],
    [{ side: { state: null } }, 'Side: Unavailable', 'unavailable', 'quiet'],
    [{ side: { state: null, unknown: true } }, 'Side: Unknown', 'unknown', 'quiet'],
    [{ side: { state: 'unlocked' } }, 'Side: Unlocked', 'unlocked', 'warn'],
    [{ mud: { state: 'locked' } }, 'Mud: Locked', 'locked', 'warn'],
    [{ front: { pending: 'unlocking' }, side: { pending: 'locking' } }, '2 moving', 'moving', 'warn'],
    [{ front: { state: 'unlocked' }, side: { pending: 'locking' } }, '2 to check', 'unlocked', 'warn'],
    [{ front: { pending: 'error' }, side: { state: 'unlocked' } }, 'Error +1', 'failed', 'fail'],
    [{ front: { pending: 'error' }, side: { state: 'jammed' } }, 'Jammed +1', 'jammed', 'fail'],
  ]
  for (const [change, home, status, flag] of cases) {
    const shown = house(change)
    assert.deepEqual([shown.home, shown.status, shown.flag], [home, status, flag])
  }
  // The sheet says the same in its summary, and gives the lock the same surface as Home.
  for (const [change, text, face] of [
    [{ front: { pending: 'unlocking' } }, 'Front unlocking', 'moving'],
    [{ mud: { pending: 'locking' } }, 'Mud locking', 'moving'],
    [{ front: { pending: 'error' } }, 'Front: Error', 'fail'],
    [{ side: { state: 'unlocked' } }, 'Check Side', 'warn'],
    [{ side: { state: null } }, 'Check Side', ''],
  ] as const) {
    const shown = house(change)
    assert.equal(shown.text, text)
    assert.deepEqual(shown.tiles.map(surface).filter(Boolean), face ? [face] : [])
  }
})

test('a missing lock leaves the others their own request and error, and the card never says All OK', () => {
  for (const missing of Object.keys(HOUSE).filter((key) => HOUSE[key as keyof typeof HOUSE].kind === 'lock')) {
    for (const [pending, value, flag] of [['unlocking', 'Unlocking', 'warn'], ['error', 'Error', 'fail']]) {
      const left = Object.entries(HOUSE).filter(([key]) => key !== missing)
      const model = Object.fromEntries(left.map(([key, row]) =>
        [key, row.kind === 'lock' ? { ...row, state: 'locked', expectUnlocked: undefined, pending } : row]))
      const { tiles, counts } = accessSheet(entriesOf(model, 'locks'), NOW)
      const locks = tiles.filter((tile) => tile.entry.kind === 'lock')
      assert.deepEqual(locks.map((tile) => [tile.value, tile.flag]), Array(3).fill([value, flag]), `without ${missing}`)
      assert.equal(counts[0].flag, flag)
      assert.ok(counts.every((count) => count.text !== 'All OK'))
    }
  }
})

test('each lock in the sheet shows its own request, and a failed one still says how the lock stands', () => {
  const { tiles } = house({ front: { pending: 'unlocking' }, side: { pending: 'error' } })
  const by = Object.fromEntries(tiles.map((tile) => [tile.entry.label, tile]))
  assert.deepEqual(['Front', 'Side', 'Cellar', 'Mud'].map((name) => [by[name].value, by[name].flag]), [
    ['Unlocking', 'warn'], ['Error', 'fail'], ['Locked', ''], ['Unlocked', ''],
  ])
  for (const name of ['Front', 'Side']) assert.ok(by[name].lines.includes('Still locked'), name)
  assert.ok(house({ mud: { pending: 'locking' } }).tiles.some((tile) => tile.lines.includes('Still unlocked')))
  assert.equal(by.Side.entry.state, 'locked', 'the reported state is kept')
})

test('a lock recovers as soon as the gateway drops the request', () => {
  for (const pending of ['unlocking', 'error']) {
    assert.notEqual(house({ front: { pending } }).home, 'All OK')
    assert.equal(house({ front: { pending: undefined } }).home, 'All OK')
    assert.equal(house({ front: { state: 'unlocked' } }).home, 'Front: Unlocked')
  }
})

test('only the three known requests on a readable Home lock are believed', () => {
  for (const pending of ['idle', '', 'Error', 'constructor', true, null, 1, ['error']]) assert.equal(house({ front: { pending } }).home, 'All OK')
  assert.equal(house({ front: { pending: 'error', state: null } }).home, 'Front: Unavailable')
  const [cover] = entriesOf({ door: { ...raw('cover', 'closed', { device_class: 'garage' }, 'garage'), pending: 'error' } }, 'garage')
  assert.equal(cover.pending, undefined)
})

test('a room page reads the same request beside its own lock', () => {
  const [row] = readView('rooms/entrance', { z01: { ...raw('lock', 'locked', {}, 'doors', 'Sample door'), pending: 'unlocking', expectUnlocked: true } }).entries
  assert.equal(row.pending, 'unlocking')
  assert.equal(describe(row, NOW).value, 'Unlocking')
  assert.equal(row.state, 'locked')
  assert.equal(row.expectUnlocked, undefined, 'only Home knows what the whole house expects')
})
