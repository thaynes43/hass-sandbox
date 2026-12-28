import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { posix as path } from 'node:path'
import test from 'node:test'
import {
  HEALTH_RANKS, alertCount, alertHistory, faultText, healthBoard, muteStatus, repairText, resultsOf, roundProgress, wallLabel, type HealthBoard, type HealthRank,
} from '../src/core/health-detail.ts'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { clockText, describe, healthFact, healthReadings, hiddenCue, readView, type Entry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

const stamp = '2031-12-31 23:58:00'
const at = new Date(2031, 11, 31, 23, 58).getTime()

type Raw = { kind?: string; state?: string | null; attributes?: Record<string, unknown>; label?: string }

function health(model: Record<string, Raw>): readonly Entry[] {
  const raw = Object.fromEntries(Object.entries(model).map(([key, { kind = 'sensor', state = null, attributes = {}, label }]) =>
    // The gateway sends the moment beside the state of a date that it can read.
    [key, { label: label ?? `Made-up ${key}`, group: 'health', kind, state, ...(kind === 'input_datetime' && state === stamp && { beat: at / 1000 }), attributes }]))
  return readView('home', raw).byGroup.health ?? []
}

function ranks(board: HealthBoard): Record<string, HealthRank> {
  const all = [...(board.heartbeat ? [board.heartbeat] : []), ...board.lanes.flatMap(({ checks }) => checks)]
  return Object.fromEntries(all.map(({ entry, rank }) => [entry.key, rank]))
}

test('an empty Health group makes an empty board with no claim', () => {
  assert.deepEqual(healthBoard([], at), { heartbeat: null, lanes: [], tally: [], worst: null, total: 0 })
})

test('the heartbeat is graded only by its described age and keeps its raw timestamp', () => {
  const beat = (state: string | null, now: number) => healthBoard(health({ beat: { kind: 'input_datetime', state } }), now).heartbeat
  const fresh = beat(stamp, at + 12_000)
  assert.deepEqual([fresh?.rank, fresh?.word, fresh?.reading.value, fresh?.reading.detail], ['ok', 'On time', '12s ago', `Last reported ${clockText(stamp, at + 12_000)}`])
  assert.deepEqual([beat(stamp, at + 180_000)?.rank, beat(stamp, at + 180_000)?.reading.value], ['ok', '3m ago'])
  const late = beat(stamp, at + 180_001)
  assert.deepEqual([late?.rank, late?.word, late?.reading.value, late?.reading.detail], ['overdue', 'Overdue', 'Stale · 3m', `Last reported ${clockText(stamp, at + 180_001)}`])
  assert.deepEqual([beat(stamp, at - 2000)?.rank, beat(stamp, at - 2000)?.reading.value], ['ok', 'Within 5s'])
  for (const state of [null, 'unavailable', 'unknown', '', 'garbled', '2032-01-01 00:00:00']) {
    const none = beat(state, at)
    assert.deepEqual([none?.rank, none?.word, none?.reading.tone], ['missing', 'No reading', 'na'], String(state))
  }
  const board = healthBoard(health({ beat: { kind: 'input_datetime', state: stamp } }), at + 240_000)
  assert.deepEqual([board.worst, board.total, board.lanes, board.tally], ['overdue', 1, [], []])
})

test('a reading is flagged, missing or clear only when it says so itself', () => {
  const board = healthBoard(health({
    a_plain: { state: '27' },
    b_on: { kind: 'binary_sensor', state: 'on' },
    c_off: { kind: 'binary_sensor', state: 'off' },
    d_text: { kind: 'input_text', state: 'refill' },
    e_near: { state: 'not ok' },
    f_idle: { state: 'idle' },
    g_switch: { kind: 'switch', state: 'on' },
    h_running: { kind: 'binary_sensor', state: 'off', attributes: { device_class: 'running' } },
    i_odd: { kind: 'binary_sensor', state: 'tripped', attributes: { device_class: 'problem' } },
    j_number: { state: '0', attributes: { unit_of_measurement: 'made-up' } },
    k_problem: { kind: 'binary_sensor', state: 'on', attributes: { device_class: 'problem' } },
    l_fine: { kind: 'binary_sensor', state: 'off', attributes: { device_class: 'problem' } },
    m_link: { kind: 'binary_sensor', state: 'off', attributes: { device_class: 'connectivity' } },
    n_linked: { kind: 'binary_sensor', state: 'on', attributes: { device_class: 'connectivity' } },
    o_low: { kind: 'binary_sensor', state: 'on', attributes: { device_class: 'battery' } },
    p_word: { state: 'critical' },
    q_word: { state: ' Warning ' },
    r_word: { state: 'degraded' },
    s_word: { state: 'ok' },
    t_none: { state: null },
    u_none: { state: 'unavailable' },
    v_none: { state: 'unknown' },
    w_word: { kind: 'binary_sensor', state: 'critical' },
  }), at)
  assert.deepEqual(ranks(board), {
    a_plain: 'reported', b_on: 'reported', c_off: 'reported', d_text: 'reported', e_near: 'reported', f_idle: 'reported',
    g_switch: 'reported', h_running: 'reported', i_odd: 'reported', j_number: 'reported',
    k_problem: 'fault', l_fine: 'ok', m_link: 'fault', n_linked: 'ok', o_low: 'fault',
    p_word: 'fault', q_word: 'fault', r_word: 'fault', s_word: 'ok',
    t_none: 'missing', u_none: 'missing', v_none: 'missing', w_word: 'reported',
  })
  assert.equal(board.heartbeat, null)
  assert.equal(board.worst, 'fault')
})

test('lanes run from actionable to clear and keep the incoming order inside each', () => {
  const entries = health({
    a_fine: { kind: 'binary_sensor', state: 'off', attributes: { device_class: 'problem' } },
    b_plain: { state: '27' },
    c_none: { state: null },
    d_beat: { kind: 'input_datetime', state: stamp },
    e_bad: { state: 'critical', attributes: { message: 'Made-up reason' } },
    f_none: { state: 'unknown' },
    g_bad: { kind: 'binary_sensor', state: 'on', attributes: { device_class: 'problem' } },
  })
  const frozen = JSON.stringify(entries)
  const board = healthBoard(entries, at + 5000)
  assert.deepEqual(board.lanes.map(({ rank, title, checks }) => [rank, title, checks.map(({ entry }) => entry.key)]), [
    ['fault', 'Needs attention', ['e_bad', 'g_bad']],
    ['missing', 'No reading', ['c_none', 'f_none']],
    ['reported', 'Reported as is', ['b_plain']],
    ['ok', 'Reported OK', ['a_fine']],
  ])
  assert.deepEqual(board.tally, [
    { rank: 'fault', count: 2, words: 'need attention' },
    { rank: 'missing', count: 2, words: 'with no reading' },
    { rank: 'reported', count: 1, words: 'reported as is' },
    { rank: 'ok', count: 1, words: 'reported OK' },
  ])
  assert.deepEqual([board.heartbeat?.entry.key, board.heartbeat?.rank, board.worst, board.total], ['d_beat', 'ok', 'fault', 7])
  // Each entry is on the board once, with exactly what the shared reading and attribute rows say.
  const shown = [board.heartbeat!, ...board.lanes.flatMap(({ checks }) => checks)]
  assert.deepEqual(shown.map(({ entry }) => entry.key).sort(), entries.map(({ key }) => key))
  for (const check of shown) {
    assert.deepEqual(check.reading, describe(check.entry, at + 5000))
    assert.deepEqual(check.rows, attributeRows(check.entry, at + 5000))
    assert.equal(entries.includes(check.entry), true)
  }
  assert.equal(JSON.stringify(entries), frozen)
  assert.deepEqual(healthBoard(health({ a: { state: 'critical' } }), at).tally, [{ rank: 'fault', count: 1, words: 'needs attention' }])
  assert.deepEqual(HEALTH_RANKS, ['overdue', 'fault', 'missing', 'reported', 'ok'])
})

test('several date readings are not a heartbeat and nothing is called overdue', () => {
  const board = healthBoard(health({
    a_date: { kind: 'input_datetime', state: stamp },
    b_date: { kind: 'input_datetime', state: '2031-12-01 00:00:00' },
  }), at + 86_400_000)
  assert.equal(board.heartbeat, null)
  assert.deepEqual(board.lanes.map(({ rank, checks }) => [rank, checks.map(({ reading }) => reading.value)]), [
    ['reported', [stamp, '2031-12-01 00:00:00']],
  ])
  assert.equal(board.worst, 'reported')
})

test('the board follows changed entries and the moving clock', () => {
  const model: Record<string, Raw> = {
    a_beat: { kind: 'input_datetime', state: stamp },
    b_check: { state: 'ok' },
    c_check: { state: 'ok' },
  }
  const before = healthBoard(health(model), at + 1000)
  assert.deepEqual([before.worst, before.heartbeat?.reading.value, before.lanes.map(({ rank }) => rank)], ['ok', '1s ago', ['ok']])
  const later = healthBoard(health(model), at + 200_000)
  assert.deepEqual([later.worst, later.heartbeat?.rank, later.heartbeat?.reading.value], ['overdue', 'overdue', 'Stale · 3m'])
  const changed = healthBoard(health({ ...model, b_check: { state: 'critical' }, d_check: { state: null } }), at + 1000)
  assert.deepEqual(ranks(changed), { a_beat: 'ok', b_check: 'fault', c_check: 'ok', d_check: 'missing' })
  const removed = healthBoard(health({ c_check: { state: 'ok' } }), at + 1000)
  assert.deepEqual([removed.heartbeat, removed.total, removed.worst], [null, 1, 'ok'])
})

test('a long reading is marked for drill-in and a short one is not', () => {
  const text = 'Made-up words. '.repeat(30).trim()
  const board = healthBoard(health({
    a_short: { state: 'critical', attributes: { message: 'Made-up reason' } },
    b_message: { state: 'critical', attributes: { message: text } },
    c_state: { kind: 'input_text', state: text },
    d_edge: { state: 'x'.repeat(24) },
    e_edge: { state: 'x'.repeat(25) },
  }), at)
  const flags = Object.fromEntries(board.lanes.flatMap(({ checks }) => checks).map(({ entry, long, wordy }) => [entry.key, [long, wordy]]))
  assert.deepEqual(flags, {
    a_short: [false, false], b_message: [true, false], c_state: [true, true], d_edge: [false, false], e_edge: [false, true],
  })
  const full = board.lanes.flatMap(({ checks }) => checks).find(({ entry }) => entry.key === 'b_message')
  assert.equal(full?.reading.detail, text)
})

const root = new URL('../', import.meta.url)

function filesUnder(directory: string): string[] {
  return readdirSync(new URL(directory + '/', root), { withFileTypes: true }).flatMap((entry) => {
    const file = path.join(directory, entry.name)
    if (entry.isDirectory()) return filesUnder(file)
    return /\.(svelte|[cm]?[jt]sx?|css)$/.test(file) ? [file] : []
  })
}

const VIEW = 'src/views/HealthDetail.svelte'
const DETAIL = 'src/views/Detail.svelte'

/** Detail.svelte with the Health board in place of its sheets for Home's Health group: the wire this view is made for. */
function wired(detail: string): string {
  const sheets = detail.slice(detail.indexOf('  <div class="sheets"'), detail.lastIndexOf('</div>'))
  if (detail.includes('HealthDetail')) return detail
  return detail
    .replace("import Icon from '../shell/Icon.svelte'", "import Icon from '../shell/Icon.svelte'\n  import HealthDetail from './HealthDetail.svelte'")
    .replace(sheets, `  {#if $detail?.group === 'health' && $view.viewId === 'home'}\n    <HealthDetail {entries} now={$now} />\n  {:else}\n${sheets}  {/if}\n`)
}

test('the view holds the Home guardrails once wired, with no timer, listener, link or network of its own', async () => {
  const sources = new Map(['index.html', ...filesUnder('src')].map((file) => [file, readFileSync(new URL(file, root), 'utf8')]))
  const view = sources.get(VIEW)
  assert.ok(view, 'the view exists')
  sources.set(DETAIL, wired(sources.get(DETAIL) ?? ''))
  assert.match(sources.get(DETAIL) ?? '', /<HealthDetail \{entries\} now=\{\$now\} \/>/)
  const guardrails = './panel-guardrails.mjs'
  const { inspectPanel } = (await import(guardrails)) as {
    inspectPanel: (files: Map<string, string>) => { violations: string[]; coverage: { homeTemplatesInspected: number } }
  }
  const unwired = new Map(sources).set(DETAIL, (sources.get(DETAIL) ?? '').replace("void import('./HealthDetail.svelte')", 'void Promise.resolve()'))
  const { violations, coverage } = inspectPanel(sources)
  assert.deepEqual(violations, [])
  // The wired view is one more template the guardrails walked.
  assert.notDeepEqual(inspectPanel(unwired).violations, [])
  assert.ok(coverage.homeTemplatesInspected >= 7)

  assert.match(view, /data-testid="health-detail"/)
  assert.equal(view.match(/data-testid="detail-\{/g)?.length, 2, 'one sheet for the heartbeat and one for each check')
  assert.match(view, /let \{ entries, now \}: \{ entries: readonly Entry\[\]; now: number \} = \$props\(\)/)
  assert.doesNotMatch(view, /setTimeout|setInterval|requestAnimationFrame|addEventListener|\$effect|onMount|fetch\(|WebSocket|https?:|href=|<a\b|runtime\.ts/)
  const core = sources.get('src/core/health-detail.ts') ?? ''
  assert.doesNotMatch(core, /setTimeout|setInterval|Date\.now|new Date|fetch\(|https?:|document|window/)
})

test('an unrecognized device class cannot borrow a label or an OK state', () => {
  const entries = health({ odd: { kind: 'binary_sensor', state: 'on', attributes: { device_class: 'constructor' } } })
  assert.equal(describe(entries[0], at).value, 'On')
  assert.equal(ranks(healthBoard(entries, at)).odd, 'reported')
})

test('a half-width Health card says the state, and all is well only when every check says so', () => {
  const said = (states: Record<string, string | null>, now = at, offline = false) => healthFact(healthReadings(health({
    beat: { kind: 'input_datetime', state: stamp },
    summary: { kind: 'appdaemon', state: 'summary' in states ? states.summary : 'ok' },
    a: { kind: 'dependency', state: 'ok' },
    b: { kind: 'checker', state: 'ok' },
    ...Object.fromEntries(Object.entries(states).filter(([key]) => key !== 'summary')
      .map(([key, state]) => [key, { kind: key === 'a' ? 'dependency' : 'checker', state }])),
  }), now, offline))
  assert.equal(said({}), 'All OK')
  // The overall state repeats the worst check, so it is not one more fault.
  assert.equal(said({ summary: 'critical', b: 'critical' }), '1 failing')
  assert.equal(said({ summary: 'critical', a: 'degraded', b: 'warning', c: 'critical', d: null }), '3 failing')
  const unsure: Record<string, string | null>[] = [{ b: null }, { a: null }, { summary: null }, { summary: 'critical' }]
  for (const states of unsure) {
    assert.equal(said(states), 'Unknown', JSON.stringify(states))
  }
  assert.equal(said({}, at + 180_001), 'Unknown', 'an old report proves nothing')
  assert.equal(said({}, at, true), 'Unknown')

  const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
  const card = read('../src/views/GroupCard.svelte')
  assert.match(card, /: checks && half \? healthFact\(entries\)/)
  assert.match(card, /\{:else if checks && !half\}\s+\{@const beat/, 'the age does not take the line of the state')
  // Hidden, not removed: the ring round the card reads the worst state from them.
  assert.match(card, /\{:else if checks\}\s+<HealthGlance/)
  assert.match(read('../src/styles/checkers.css'), /\[data-fit='half'\] \.checkers, [^{]*\.failing:empty \{ display: none; \}/)
})

test('a Health card on Home shows only whole rows, and its head counts those among the others that need a look', () => {
  // A compact place showed the top pixels of a second row, and faults below the card's edge went uncounted.
  assert.equal(hiddenCue([]), '')
  assert.equal(hiddenCue(['ok', 'ok']), '', 'rows that are well need no word')
  assert.equal(hiddenCue(['ok', 'unknown', 'unknown']), '+2 unknown')
  assert.equal(hiddenCue(['critical', 'unknown', 'warning', 'ok', 'degraded']), '+3 failing', 'a fault before an unknown')

  const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
  const glance = read('../src/views/HealthGlance.svelte')
  // Every row, and the line that sums up the checks a short display leaves out, is watched inside the card itself,
  // the scroll box, so a row shows only while all of it is inside, wherever the card is scrolled.
  assert.match(glance, /bind:this=\{list\}/)
  assert.match(glance, /rows = \[\.\.\.\(box\?\.querySelectorAll<globalThis\.HTMLElement>\('\[data-state\], \.rest'\) \?\? \[\]\)\]/)
  assert.match(glance, /new globalThis\.IntersectionObserver\(/)
  assert.match(glance, /\{ root: box\.parentElement, threshold: \[0, 0\.99\] \}/)
  assert.match(glance, /for \(const row of rows\) watch\.observe\(row\)/)
  assert.match(glance, /style\.visibility = intersectionRatio > 0\.99 \? '' : 'hidden'/)
  // A row the page leaves out is not counted, and a hidden summing line counts every check it stands for.
  assert.match(glance, /row\.style\.visibility && row\.getClientRects\(\)\.length\s+\? row\.dataset\.state \?\? rest\.map\(\(\{ state \}\) => state \?\? 'unknown'\) : \[\]/)
  // With a stale or lost heartbeat every check is unknown, and the head's age already says so.
  assert.match(glance, /const known = \$derived\(entries\.some\(\(entry\) => entry\.healthHeartbeat && describe\(entry, now\)\.tone === 'idle'\)\)/)
  assert.match(glance, /fitted\(known \? hiddenCue\(/)
  assert.match(glance, /return \(\) => watch\.disconnect\(\)/)
  // The count takes the room of the heartbeat's name, so the head keeps its width and the age stays. It is not in the
  // age's span, which a held Home hides: the rows it counts still show.
  const card = read('../src/views/GroupCard.svelte')
  assert.match(card, /<span class="fact" hidden=\{!cue\}>\{cue\}<\/span>\s+<span class="beat">\{cue \? '' : 'AppDaemon '\}<span>· /)
  assert.match(card, /<HealthGlance \{entries\} now=\{healthTime\} fitted=\{\(text\) => \(cue = text\)\} \/>/)
})

test('a lost source or missing, invalid or expired heartbeat clears the entire checker board', () => {
  const rows = health({
    summary: { kind: 'appdaemon', state: 'ok' },
    other: { kind: 'sensor', state: 'warning' },
    a: { kind: 'dependency', state: 'ok' },
    b: { kind: 'checker', state: 'degraded' },
    c: { kind: 'checker', state: null },
    beat: { kind: 'input_datetime', state: stamp },
  })
  const fresh = healthReadings(rows, at + 180_000, false)
  assert.equal(fresh, rows)
  assert.deepEqual(ranks(healthBoard(fresh, at)), { summary: 'ok', other: 'fault', a: 'ok', b: 'fault', c: 'missing', beat: 'ok' })
  for (const lost of [
    healthReadings(rows, at, true),
    healthReadings(rows, at + 180_001, false),
    healthReadings(rows.filter((row) => !row.healthHeartbeat), at, false),
    healthReadings(rows.map((row) => row.healthHeartbeat ? { ...row, state: 'bad', beat: undefined } : row), at, false),
  ]) {
    assert.deepEqual(lost.filter((row) => !row.healthHeartbeat).map((row) => row.state), [null, null, null, 'warning', null])
  }
  assert.equal(healthBoard(healthReadings(rows, at + 180_001, false), at + 180_001).worst, 'overdue')
  assert.equal(healthReadings(rows, at, false).find((row) => row.key === 'a')?.state, 'ok')
  const legacy = health({ old: { state: 'warning' } })
  assert.equal(healthReadings(legacy, at, false), legacy)
})


const checked = '2031-12-31T23:57:32'
const ping = { name: 'Ping', state: 'ok', value: '12ms', changed: checked }
const report = {
  checked, passing: 1, total: 2, clipped: false,
  results: [ping, { name: 'Controller Status', state: 'warning', value: null, changed: null }],
}

function resultEntry(healthReport: unknown, kind = 'checker', group = 'health'): Entry {
  return readView('home', {
    hc1100: { label: 'Made-up monitor', group, kind, state: 'warning', attributes: {}, healthReport },
  }).entries[0]
}

test('the results of a check stand in the order of their names, and the report itself is not changed', () => {
  for (const kind of ['checker', 'dependency']) assert.deepEqual(resultsOf(resultEntry(report, kind)), [report.results[1], ping])
  assert.equal(report.results[0].name, 'Ping')
  const named = ['Light 10', 'Light 2', 'light 1'].map(name => ({ ...ping, name }))
  assert.deepEqual(resultsOf(resultEntry({ ...report, results: named }))?.map(({ name }) => name), ['light 1', 'Light 2', 'Light 10'])
  assert.deepEqual(resultsOf(resultEntry({ ...report, results: [] })), [])
  assert.equal(resultsOf(resultEntry(undefined)), undefined)
})

test('a report of another shape is left out and never destroys the checker', () => {
  for (const bad of [null, {}, 'text', { ...report, results: 'text' }, { ...report, results: [null] }, { ...report, results: [{ ...ping, name: 7 }] }]) {
    const entry = resultEntry(bad)
    assert.deepEqual([entry.healthReport, entry.state], [undefined, 'warning'])
  }
})

test('a selected result loses its passing rows and summary on disconnect or heartbeat expiry', () => {
  const rows = [...health({ beat: { kind: 'input_datetime', state: stamp }, summary: { kind: 'appdaemon', state: 'ok' } }),
    resultEntry(report)]
  const latest = (now: number, offline: boolean) => healthReadings(rows, now, offline).at(-1)!
  assert.equal(latest(at, false).healthReport?.passing, 1)
  assert.equal(latest(at, true).healthReport, undefined)
  assert.equal(latest(at + 180_001, false).healthReport, undefined)
  assert.equal(healthReadings([resultEntry(report)], at, false)[0].healthReport, undefined)
  assert.equal(resultsOf(latest(at, false))?.[1].value, '12ms')
})

test('the newest 20 public changes across checkers and dependencies keep their reported wall times', () => {
  const event = { name: 'Ping', time: checked, before: 'critical', after: 'ok', seconds: 121 }
  const older = { ...event, time: '2031-12-25T00:00:00' }
  const mute = { ...event, name: 'Alerts', before: 'unmuted', after: 'muted', seconds: null }
  const repair = { ...event, name: 'Auto-repair', before: 'in_progress', after: 'success', seconds: null }
  const rows = [
    resultEntry({ ...report, history: Array(17).fill(older) }),
    resultEntry({ ...report, history: [event, mute, repair] }, 'dependency'),
  ]
  const alerts = alertHistory(rows)
  assert.equal(alerts.length, 20)
  assert.deepEqual(alerts[0], {
    name: 'Ping', label: 'Made-up monitor', time: checked, sign: 'ok', words: 'critical for 2m → OK',
  })
  assert.deepEqual([alerts[1].sign, alerts[1].words], ['muted', 'unmuted → muted'])
  assert.deepEqual([alerts[2].sign, alerts[2].words], ['success', 'in progress → success'])
  assert.equal(alerts[3].time, older.time)
  assert.deepEqual(alertHistory([resultEntry(report), resultEntry(undefined)]), [])
})

test('a note stands in the history with its author, and the history says how much there is', () => {
  const change = { name: 'Ping', time: checked, before: 'critical', after: 'ok', seconds: null }
  const rows = [
    resultEntry({ ...report, alerts: 31, history: [change, { name: 'Agent', time: '2032-01-01T08:00:00', note: 'Restarted the made-up plug.' }] }),
    resultEntry({ ...report, alerts: 4 }, 'dependency'), resultEntry(report), resultEntry(undefined),
  ]
  const [note, line] = alertHistory(rows)
  assert.deepEqual(note, { name: 'Agent', label: 'Made-up monitor', time: '2032-01-01T08:00:00', sign: 'note', words: 'Restarted the made-up plug.' })
  assert.equal(line.words, 'critical → OK')
  assert.equal(alertCount(rows), 35)
})

test('alert history and paging status are live readings and disappear with an expired heartbeat', () => {
  const event = { name: 'Alerts', time: checked, before: 'unmuted', after: 'muted' }
  const checker = resultEntry({ ...report, history: [event], muted: true, until: '2032-01-01T12:00:00' })
  assert.equal(muteStatus(checker, at), 'Alerts muted until Jan 1, 12:00 PM')
  assert.equal(muteStatus(resultEntry({ ...report, muted: true, until: null }), at), 'Alerts muted')
  assert.equal(muteStatus(resultEntry({ ...report, muted: false, until: null }), at), null)
  assert.equal(muteStatus(resultEntry(report), at), null)
  const entries = [...health({ beat: { kind: 'input_datetime', state: stamp } }), checker]
  assert.equal(alertHistory(healthReadings(entries, at, false)).length, 1)
  for (const readings of [healthReadings(entries, at, true), healthReadings(entries, at + 180_001, false)]) {
    assert.deepEqual(alertHistory(readings), [])
    assert.equal(muteStatus(readings.at(-1)!, at), null)
  }
})

test('a published time reads as a clock time today and with its date on any other day', () => {
  const noon = Date.UTC(2031, 11, 31, 17)
  for (const [raw, text] of [
    ['2031-12-31T00:05:09', '12:05 AM'], ['2031-12-31T12:00:00', '12:00 PM'], ['2031-12-30T23:59:59', 'Dec 30, 11:59 PM'], ['2032-01-02T09:25:00', 'Jan 2, 9:25 AM'],
    [null, ''], [undefined, ''],
  ] as const) assert.equal(wallLabel(raw, noon), text, String(raw))
})

test('a failing check names its first failing result and counts the others', () => {
  const result = (name: string, state: string, value: string | null) => ({ name, state, value, changed: null })
  const why = (...results: unknown[]) => faultText(resultsOf(resultEntry({ ...report, passing: null, total: null, results })))
  assert.equal(why(result('Ping', 'critical', 'Timeout')), 'Ping: Timeout')
  assert.equal(why(result('Ping', 'critical', 'critical'), result('Ready', 'ok', '1')), 'Ping')
  assert.equal(why(result('Ping', 'critical', null), result('Battery', 'warning', '12%'), result('Web UI', 'degraded', null)), 'Battery: 12% and 2 more')
  assert.equal(why(result('Ping', 'ok', '12ms')), '')
  assert.equal(faultText(undefined), '')
})

test('a round of checks is counted from the times the controller reports', () => {
  const at = (time: string | null) => resultEntry({ ...report, checked: time })
  const rows = [at('2031-12-31T23:57:32'), at('2031-12-31T23:58:00'), at('2031-12-31T23:58:09'), at(null), resultEntry(undefined)]
  const now = new Date(2031, 11, 31, 23, 58, 9).getTime()
  assert.deepEqual(roundProgress(rows, '2031-12-31T23:58:00', now), [2, 3])
  assert.deepEqual(roundProgress(rows, '2031-12-31T23:59:00', now), [0, 3])
  // The end is told for a while after the last check. A round that never ends stays as it is.
  assert.deepEqual(roundProgress(rows, '2031-12-31T23:57:32', now + 19_999), [3, 3])
  assert.equal(roundProgress(rows, '2031-12-31T23:57:32', now + 20_000), null)
  assert.deepEqual(roundProgress(rows, '2031-12-31T23:58:00', now + 600_000), [2, 3])
  // Without the link no check reports a time. None is not "all 0".
  for (const none of [[], [at(null), resultEntry(undefined)]]) assert.equal(roundProgress(none, '2031-12-31T23:59:00', now), null)
})

test('a note lies over the words of the heartbeat, and a key on a card has a color of its own', () => {
  const source = readFileSync(new URL('../src/views/HealthDetail.svelte', import.meta.url), 'utf8')
  const rule = (selector: string) => source.split(`\n  ${selector} {\n`)[1]?.split('}')[0] ?? ''
  assert.match(rule('.note'), /position: absolute;\s+inset: 0;/)
  assert.match(rule('.beat'), /position: relative;/)
  assert.equal(source.match(/\{@render note\(\)\}\s+<\/(?:article|div)>/g)?.length, 2, 'with and without a heartbeat')
  assert.match(rule('.chip:not(.tint, .fail)'), /background: var\(--high\);/)
})

test('a pending repair counts down and its outcome stays in words', () => {
  const at = Date.UTC(2031, 11, 31, 17)
  const raw = { status: 'pending', due: at / 1000 + 250, last: '2031-12-30T09:25:00', auto: true, delay: 5, min: 1, max: 60, step: 1 }
  const read = (change: Record<string, unknown> = {}) => resultEntry({ ...report, repair: { ...raw, ...change } }).healthReport?.repair
  const repair = read()!
  assert.equal(repairText(repair, at), 'Auto-repair in 4m 10s')
  assert.equal(repairText(repair, at + 191_000), 'Auto-repair in 59s')
  assert.equal(repairText(repair, at + 250_000), 'Starting repair…')
  assert.equal(repairText(read({ due: null })!, at), 'Auto-repair is pending')
  assert.equal(repairText(read({ status: 'in_progress', due: null })!, at), 'Repair in progress')
  assert.equal(repairText(read({ status: 'failed', due: null })!, at), 'Repair failed')
  assert.equal(repairText(read({ status: 'idle', due: null })!, at), '')
  // The controller's own words say why, and when it cuts the power again by itself.
  assert.equal(repairText(read({ status: 'failed', due: null, says: 'Did not recover after 420s (attempt 2; retry at 9:40 PM)' })!, at),
    'Repair failed · Did not recover after 420s (attempt 2; retry at 9:40 PM)')
})
