import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import { holdPin, lifetimeText, priorityText } from '../src/core/notice-detail.ts'
import {
  MAX_NOTICES,
  MAX_NOTICE_CHARS,
  SWIPE_MIN_PX,
  glanceFit,
  keyStep,
  locate,
  noticeGlance,
  noticeMark,
  noticeScale,
  noticeSheet,
  noticeTurn,
  noticesOf,
  pinAt,
  stepPin,
  swipeStep,
  type Notice,
  type NoticeEntry,
  type NoticeHold,
  type Pin,
} from '../src/core/notice-view.ts'
import { formatClock, type Entry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

const NOW = new Date(2031, 0, 6, 12, 0, 0).getTime()

function notice(text: string, active = false): Notice {
  return { text, active }
}

function sensor(notices?: unknown, patch: Partial<Entry> = {}): Entry {
  const entry: Entry = {
    key: 'notice_001',
    label: 'Test notices',
    group: 'notifications',
    kind: 'sensor',
    state: 'on',
    attributes: { message: 'Sample two' },
    ...patch,
  }
  return notices === undefined ? entry : ({ ...entry, notices } as NoticeEntry)
}

const THREE = [notice('Sample one'), notice('Sample two', true), notice('Sample three')]

/** The place a reader ends on after a run of steps, each taken from the sheet as it then is. */
function walk(entry: Entry, steps: readonly number[], from: Pin | null = null): Pin | null {
  return steps.reduce<Pin | null>((pin, delta) => stepPin(noticeSheet(entry, NOW, pin), delta) ?? pin, from)
}

test('an entry with no list, or a list of the wrong shape, reads as having none', () => {
  assert.equal(noticesOf(sensor()), null)
  for (const wrong of [null, 'Sample', 7, { text: 'Sample', active: true }]) {
    assert.equal(noticesOf(sensor(wrong)), null, JSON.stringify(wrong))
  }
  assert.deepEqual(noticesOf(sensor([])), [])
})

test('the list keeps publisher order and leaves out blank or wrongly shaped items', () => {
  const raw = [notice('Sample one'), null, 'Sample', { text: 9, active: true }, notice('   '), { text: ' Sample two ' }, notice('Sample three', true)]
  assert.deepEqual(noticesOf(sensor(raw)), [notice('Sample one'), notice('Sample two'), notice('Sample three', true)])
})

test('the list is held to 32 texts of 512 characters, with at most one active', () => {
  const many = Array.from({ length: MAX_NOTICES + 8 }, (_, at) => notice(`Sample ${at + 1}`, at === 3 || at === 5 || at === 35))
  const listed = noticesOf(sensor(many)) ?? []
  assert.equal(listed.length, MAX_NOTICES)
  assert.equal(listed.at(-1)?.text, `Sample ${MAX_NOTICES}`)
  assert.deepEqual(listed.flatMap((item, at) => (item.active ? [at] : [])), [3])

  const long = noticesOf(sensor([notice('é'.repeat(MAX_NOTICE_CHARS + 40)), notice('😀'.repeat(MAX_NOTICE_CHARS + 1)), notice('x'.repeat(MAX_NOTICE_CHARS))])) ?? []
  assert.deepEqual(long.map((item) => Array.from(item.text).length), [MAX_NOTICE_CHARS, MAX_NOTICE_CHARS, MAX_NOTICE_CHARS])
  assert.ok(long[1].text.isWellFormed(), 'a clipped text never ends on half a character')
  // Anything truthy but not true is not the active marker.
  assert.deepEqual(noticesOf(sensor([{ text: 'Sample', active: 'true' }, { text: 'Sample two', active: 1 }]))?.map((item) => item.active), [false, false])
})

test('with no list the sheet is generic and shows the existing summary', () => {
  const sheet = noticeSheet(sensor(), NOW)
  assert.equal(sheet.mode, 'generic')
  assert.equal(sheet.reading.value, 'Sample two')
  assert.equal(sheet.shown, null)
  assert.equal(sheet.index, -1)
  assert.equal(sheet.live, true)
})

test('an unavailable sensor shows the generic unavailable state, and never a list', () => {
  for (const state of [null, 'unavailable', 'unknown']) {
    const sheet = noticeSheet(sensor(THREE, { state }), NOW, pinAt(THREE, 0))
    assert.equal(sheet.mode, 'generic', String(state))
    assert.equal(sheet.reading.tone, 'na')
    assert.equal(sheet.reading.value, state === 'unknown' ? 'Unknown' : 'Unavailable')
    assert.deepEqual(sheet.notices, [])
    assert.equal(sheet.lost, false)
  }
})

test('an empty list is its own state and keeps the summary', () => {
  const sheet = noticeSheet(sensor([], { state: '', attributes: {} }), NOW)
  assert.equal(sheet.mode, 'empty')
  assert.equal(sheet.reading.value, 'Nothing reported')
  assert.equal(stepPin(sheet, 1), null)
})

test('one text is shown with its active marker and has nowhere to step', () => {
  const sheet = noticeSheet(sensor([notice('Sample only', true)]), NOW)
  assert.equal(sheet.mode, 'list')
  assert.deepEqual([sheet.index, sheet.activeIndex, sheet.shown?.active], [0, 0, true])
  assert.equal(stepPin(sheet, 1), null)
  assert.equal(stepPin(sheet, -1), null)
})

test('the live view follows the active text, and the first text when none is active', () => {
  const entry = sensor(THREE)
  assert.deepEqual([noticeSheet(entry, NOW).index, noticeSheet(entry, NOW).live], [1, true])
  const rotated = sensor([notice('Sample one'), notice('Sample two'), notice('Sample three', true)])
  assert.equal(noticeSheet(rotated, NOW).shown?.text, 'Sample three')
  const idle = noticeSheet(sensor(THREE.map((item) => notice(item.text))), NOW)
  assert.deepEqual([idle.index, idle.activeIndex, idle.shown?.active, idle.live], [0, -1, false, true])
})

test('Previous and Next reach every text in order and go round both ends, as the deployed card does', () => {
  const texts = Array.from({ length: MAX_NOTICES }, (_, at) => notice(`Sample ${at + 1}`, at === 4))
  const entry = sensor(texts)
  const seen = new Set<string>()
  let pin = walk(entry, [-1, -1, -1, -1])
  assert.equal(pin?.index, 0)
  assert.equal(walk(entry, [-1], pin)?.index, MAX_NOTICES - 1, 'Previous goes round to the last text')
  for (let at = 0; at < MAX_NOTICES; at += 1) {
    const sheet = noticeSheet(entry, NOW, pin)
    assert.equal(sheet.index, at)
    assert.equal(sheet.live, false)
    seen.add(sheet.shown?.text ?? '')
    pin = stepPin(sheet, 1) ?? pin
  }
  assert.equal(seen.size, MAX_NOTICES)
  assert.equal(pin?.index, 0, 'Next goes round to the first text')
})

test('a reader who browses stays on their text while the display rotates', () => {
  const pin = walk(sensor(THREE), [-1])
  assert.deepEqual(pin, { text: 'Sample one', index: 0 })
  const rotated = noticeSheet(sensor([notice('Sample one'), notice('Sample two'), notice('Sample three', true)]), NOW, pin)
  assert.deepEqual([rotated.index, rotated.activeIndex, rotated.live, rotated.lost], [0, 2, false, false])
  assert.equal(rotated.shown?.active, false)
  // Rotation onto the text being read marks it, and the reader still does not move with it afterwards.
  const onto = noticeSheet(sensor([notice('Sample one', true), notice('Sample two'), notice('Sample three')]), NOW, pin)
  assert.deepEqual([onto.index, onto.shown?.active, onto.live], [0, true, false])
})

test('a reader keeps their text when the list reorders, grows or repeats a text', () => {
  const pin = pinAt(THREE, 2)
  assert.ok(pin)
  const grown = [notice('Sample new'), ...THREE]
  assert.equal(noticeSheet(sensor(grown), NOW, pin).index, 3)
  const reordered = [THREE[2], THREE[0], THREE[1]]
  assert.equal(noticeSheet(sensor(reordered), NOW, pin).index, 0)
  const repeated = [notice('Same'), notice('Other'), notice('Same'), notice('Other two'), notice('Same')]
  assert.equal(locate(repeated, { text: 'Same', index: 2 }), 2, 'the same position wins')
  assert.equal(locate(repeated, { text: 'Same', index: 3 }), 2, 'then the nearest one, the earlier of two')
  assert.equal(locate(repeated, { text: 'Same', index: 9 }), 4)
  assert.equal(locate(repeated, { text: 'Gone', index: 0 }), -1)
})

test('the view returns to live when the text being read is no longer reported, or the list clears', () => {
  const pin = pinAt(THREE, 0)
  const without = noticeSheet(sensor(THREE.slice(1)), NOW, pin)
  assert.deepEqual([without.live, without.lost, without.shown?.text], [true, true, 'Sample two'])
  // The next step is taken from the live position and replaces the old place.
  assert.deepEqual(stepPin(without, 1), { text: 'Sample three', index: 1 })
  const cleared = noticeSheet(sensor([]), NOW, pin)
  assert.deepEqual([cleared.mode, cleared.lost, cleared.live], ['empty', false, true])
  // With no place there is nothing to lose, and Back to live is just no place.
  assert.equal(noticeSheet(sensor(THREE.slice(1)), NOW, null).lost, false)
})

test('the summary is shown only when it says something the listed texts do not', () => {
  assert.equal(noticeSheet(sensor(THREE), NOW).summary, '', 'the message is already listed')
  assert.equal(noticeSheet(sensor(THREE), NOW, pinAt(THREE, 0)).summary, '', 'also while another text is read')
  const counted = sensor(THREE, { state: '3 waiting', attributes: { message: 'Sample two' } })
  assert.equal(noticeSheet(counted, NOW).summary, '3 waiting')
  const both = sensor(THREE, { state: 'Sample status', attributes: { message: 'Sample extra' } })
  assert.equal(noticeSheet(both, NOW).summary, 'Sample status · Sample extra')
})

test('several sensors each keep their own place', () => {
  const first = sensor(THREE)
  const second = sensor([notice('Other one', true), notice('Other two')], { key: 'notice_002', label: 'Other notices' })
  const pins = new Map<string, Pin | null>([[first.key, walk(first, [1])]])
  const sheets = [first, second, sensor(undefined, { key: 'notice_003' })].map((entry) => noticeSheet(entry, NOW, pins.get(entry.key) ?? null))
  assert.deepEqual(sheets.map((sheet) => [sheet.mode, sheet.index, sheet.live]), [['list', 2, false], ['list', 0, true], ['generic', -1, true]])
})

test('a long text drops a size, and the longest allowed text is still one sheet', () => {
  assert.equal(noticeScale('Sample'), 'xl')
  assert.equal(noticeScale('a\nb\nc'), 'lg')
  assert.equal(noticeScale('x'.repeat(200)), 'lg')
  assert.equal(noticeScale('x'.repeat(MAX_NOTICE_CHARS)), 'md')
  assert.equal(noticeScale(Array.from({ length: 12 }, () => 'line').join('\n')), 'md')
  const sheet = noticeSheet(sensor([notice(`${'word '.repeat(120)}end`, true)]), NOW)
  assert.equal(sheet.scale, 'md')
  assert.ok(Array.from(sheet.shown?.text ?? '').length <= MAX_NOTICE_CHARS)
})

test('a sideways swipe steps, and a tap, a short drag or a vertical move does not', () => {
  assert.equal(swipeStep(-SWIPE_MIN_PX, 0), 1, 'left is Next')
  assert.equal(swipeStep(SWIPE_MIN_PX, 0), -1, 'right is Previous')
  assert.equal(swipeStep(-200, 90), 1)
  assert.equal(swipeStep(0, 0), 0)
  assert.equal(swipeStep(-(SWIPE_MIN_PX - 1), 0), 0)
  assert.equal(swipeStep(-200, 101), 0, 'a diagonal move is left to scroll')
  assert.equal(swipeStep(10, 400), 0)
  assert.equal(swipeStep(Number.NaN, 0), 0)
})

test('only the plain arrow keys step, and never from a field being edited', () => {
  assert.equal(keyStep({ key: 'ArrowRight' }), 1)
  assert.equal(keyStep({ key: 'ArrowLeft' }), -1)
  for (const key of ['ArrowUp', 'ArrowDown', 'Home', 'End', 'Enter', ' ', 'Escape', 'a']) assert.equal(keyStep({ key }), 0, key)
  for (const held of ['altKey', 'ctrlKey', 'metaKey', 'shiftKey', 'defaultPrevented'] as const) {
    assert.equal(keyStep({ key: 'ArrowRight', [held]: true }), 0, held)
  }
  assert.equal(keyStep({ key: 'ArrowRight', target: { tagName: 'INPUT' } }), 0)
  assert.equal(keyStep({ key: 'ArrowRight', target: { tagName: 'DIV', isContentEditable: true } }), 0)
  assert.equal(keyStep({ key: 'ArrowRight', target: { tagName: 'BUTTON' } }), 1)
})

const file = new URL('../src/views/NoticeDetail.svelte', import.meta.url)
const source = readFileSync(file, 'utf8')

test('the component compiles clean and keeps its styles to itself', () => {
  const { warnings, css } = compile(source, { filename: 'NoticeDetail.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  assert.ok(css?.code, 'it has a scoped style block')
  for (const rule of css.code.split('}').filter((part) => part.includes('{'))) {
    assert.match(rule.split('{')[0], /\.svelte-[a-z0-9]+/, `scoped selector: ${rule.split('{')[0].trim()}`)
  }
})

test('the component keeps the agreed hooks and adds no timer, request, storage, command or link', () => {
  for (const hook of [
    'data-testid="notice-detail"',
    'data-testid="detail-{entry.key}"',
    '<h2 class="grow ell">{entry.label}</h2>',
    '<h2>{entry.label}</h2>',
    'data-testid="notice-previous"',
    'data-testid="notice-next"',
    'data-testid="notice-live"',
    'data-testid="notice-position"',
    'data-testid="notice-active"',
    'data-testid="notice-text"',
    'This is no longer reported.',
  ]) {
    assert.ok(source.includes(hook), hook)
  }
  // Both shapes of sheet keep the detail wrapper, and the generic one keeps the original reading.
  assert.equal(source.split('data-testid="detail-{entry.key}"').length - 1, 2)
  assert.ok(source.includes("<p class={reading.note ? 'full' : 'big'}>{reading.value}</p>"))
  assert.doesNotMatch(source, /setTimeout|setInterval|requestAnimationFrame|fetch\(|WebSocket|localStorage|sessionStorage|onMount/)
  assert.doesNotMatch(source, /https?:|\/\/[a-z]|<a\b|<img|\{@html|href=|\bsend\(|session\b|runtime\.ts/i)
  assert.equal(source.match(/\$effect\(/g)?.length, 1, 'one reactive cleanup for removed selections')
  // Steps and Back to live are chips, and a chip is at least the 64px touch target.
  assert.equal((source.match(/class="chip[ "]/g) ?? []).length, 6)
  assert.match(source, /\.top,\s*nav \{[^}]*min-height: var\(--tap\)/)
  // The stage leaves a vertical move to the page, so a swipe never blocks scrolling the text.
  assert.match(source, /\.stage \{[^}]*touch-action: pan-y/)
  assert.match(source, /class="words scroll"/)
})

// The Home card. A step is 1 or -1, as a swipe or an arrow key gives it.

/** Steps taken one after another on the same entries, and what the card then shows. */
function browse(entries: readonly Entry[], steps: readonly number[], hold: NoticeHold | null = null) {
  for (const step of steps) {
    const sheet = noticeGlance(entries, NOW, hold)
    hold = sheet ? noticeTurn(sheet, hold, step) : null
  }
  return { hold, sheet: noticeGlance(entries, NOW, hold) }
}

test('the Home card follows the text on the display, from the first list that has one', () => {
  const live = noticeGlance([sensor(THREE)], NOW)
  assert.equal(live?.shown?.text, 'Sample two')
  assert.equal(live?.live, true)
  // The publisher moves on and the card moves with it.
  assert.equal(noticeGlance([sensor([notice('Sample one'), notice('Sample two'), notice('Sample three', true)])], NOW)?.shown?.text, 'Sample three')
  // A sensor with no list, an empty one or none on the display is passed over for the first that has one.
  const second = sensor([notice('Sample four', true)], { key: 'notice_002' })
  for (const first of [sensor(), sensor([]), sensor([notice('Sample one')]), sensor(THREE, { state: 'unavailable' })]) {
    assert.equal(noticeGlance([first, second], NOW)?.entry.key, 'notice_002')
  }
  assert.equal(noticeGlance([sensor(THREE), second], NOW)?.entry.key, 'notice_001')
})

test('with no text on the display the Home card keeps its usual readings and shows nothing of its own', () => {
  for (const entries of [[], [sensor()], [sensor([])], [sensor([notice('Sample one')])], [sensor(THREE, { state: null })],
    [sensor([{ text: 7, active: true }])], [sensor(undefined, { notificationPaused: true })]]) {
    assert.equal(noticeGlance(entries, NOW), null)
    assert.equal(browse(entries, [1, -1]).hold, null)
  }
})

test('a step on the Home card reads the next or the previous text and goes round either end', () => {
  const entries = [sensor(THREE)]
  const next = browse(entries, [1])
  assert.equal(next.sheet?.shown?.text, 'Sample three')
  assert.equal(next.sheet?.live, false)
  assert.deepEqual(next.hold, { key: 'notice_001', pin: { text: 'Sample three', index: 2 } })
  assert.equal(browse(entries, [-1]).sheet?.shown?.text, 'Sample one')
  // Past either end it goes round, and a full turn is back on the display.
  assert.equal(browse(entries, [1, 1]).sheet?.shown?.text, 'Sample one')
  assert.equal(browse(entries, [-1, -1]).sheet?.shown?.text, 'Sample three')
  assert.equal(browse(entries, [1, 1, 1]).hold, null)
  // A list of one has nowhere to step.
  const one = [sensor([notice('Sample one', true)])]
  assert.equal(browse(one, [1]).hold, null)
  assert.equal(browse(one, [-1]).sheet?.live, true)
})

test('a step back onto the text on the display follows it again', () => {
  const entries = [sensor(THREE)]
  for (const steps of [[1, -1], [-1, 1], [1, 1, 1], [-1, 1, 1, -1]]) {
    const back = browse(entries, steps)
    assert.equal(back.hold, null)
    assert.equal(back.sheet?.live, true)
    assert.equal(back.sheet?.shown?.text, 'Sample two')
  }
})

test('the text chosen on Home stays through rotation, growth and reordering', () => {
  const { hold } = browse([sensor(THREE)], [1])
  const rotated = [sensor([notice('Sample one', true), notice('Sample two'), notice('Sample three')])]
  const grown = [sensor([notice('Sample zero'), notice('Sample one'), notice('Sample two'), notice('Sample three'), notice('Sample four', true)])]
  for (const entries of [rotated, grown]) {
    const sheet = noticeGlance(entries, NOW, hold)
    assert.equal(sheet?.shown?.text, 'Sample three')
    assert.equal(sheet?.live, false)
  }
  // From there the steps count from where the text is now, and reaching the display follows it.
  assert.equal(browse(grown, [1], hold).hold, null)
  assert.equal(browse(grown, [-1], hold).sheet?.shown?.text, 'Sample two')
  assert.equal(browse(rotated, [-1, -1], hold).hold, null)
})

test('a visible choice survives a filtered active row or an earlier sensor becoming active', () => {
  const selected = sensor(THREE, { key: 'notice_002' })
  const { hold } = browse([selected], [1])
  const filtered = sensor([notice('Sample three')], { key: selected.key })
  const earlier = sensor(THREE)
  for (const entries of [[filtered], [earlier, selected], [earlier, filtered]]) {
    const sheet = noticeGlance(entries, NOW, hold)
    assert.equal(sheet?.entry.key, selected.key)
    assert.equal(sheet?.shown?.text, 'Sample three')
    assert.equal(sheet?.live, false)
  }
  assert.equal(noticeGlance([earlier, { ...filtered, state: null }], NOW, hold)?.entry.key, earlier.key)
})

test('a swipe can only finish on the same source, row and text', () => {
  const mark = (active: number, key = 'notice_001', text = 'Same') =>
    noticeMark(noticeGlance([sensor([notice(text, active === 0), notice('Other'), notice(text, active === 2)], { key })], NOW))
  assert.equal(noticeMark(null), undefined)
  assert.equal(mark(0), mark(0))
  assert.notEqual(mark(0), mark(2))
  assert.notEqual(mark(0), mark(0, 'notice_002'))
  assert.notEqual(mark(0), mark(0, 'notice_001', 'Changed'))
})

test('a chosen text that is no longer listed gives way to the display, and a step from there starts afresh', () => {
  const { hold } = browse([sensor(THREE)], [1])
  const gone = [sensor([notice('Sample one'), notice('Sample two', true), notice('Sample five')])]
  const sheet = noticeGlance(gone, NOW, hold)
  assert.equal(sheet?.live, true)
  assert.equal(sheet?.lost, true)
  assert.equal(sheet?.shown?.text, 'Sample two')
  // The stale place is never handed back, moved or not.
  assert.deepEqual(browse(gone, [1], hold).hold, { key: 'notice_001', pin: { text: 'Sample five', index: 2 } })
  assert.equal(browse([sensor([notice('Sample two', true)])], [1], hold).hold, null)
  // A place belongs to its sensor: the same words under another sensor are not the reader's place.
  const other = noticeGlance([sensor(THREE, { key: 'notice_002' })], NOW, hold)
  assert.equal(other?.live, true)
  assert.equal(other?.shown?.text, 'Sample two')
  // Nothing is made up when the list clears.
  assert.equal(noticeGlance([sensor([])], NOW, hold), null)
})

test('browsing reads the entries it is handed and changes none of them', () => {
  const entries = Object.freeze([Object.freeze(sensor(Object.freeze(THREE.map((item) => Object.freeze(item)))))])
  const before = JSON.stringify(entries)
  const { hold, sheet } = browse(entries, [1, -1, -1])
  assert.equal(sheet?.shown?.text, 'Sample one')
  assert.equal(JSON.stringify(entries), before)
  assert.deepEqual(noticeGlance(entries, NOW, hold), sheet)
})

test('the text fits the rows of every place on Home, with and without the line under it', () => {
  // The rows of each place as the card counts them, and the letters to a line there.
  const perLine = 32
  for (const room of [2, 3, 4, 5, 6]) {
    for (const marked of [false, true]) {
      for (const text of ['Sample', 'x'.repeat(perLine * room), 'x'.repeat(MAX_NOTICE_CHARS)]) {
        const { lines, dense } = glanceFit(text, room, perLine, marked)
        assert.ok(Number.isInteger(lines) && lines >= 1 && lines <= 9, `a line class exists for ${lines}`)
        assert.ok(lines * (dense ? 22 : 30) + (marked ? 30 : 0) <= room * 30, `${lines} lines in ${room} rows`)
        assert.equal(dense, text.length > (room - (marked ? 1 : 0)) * perLine)
      }
    }
  }
  // A place the card cannot count still shows one line.
  assert.deepEqual(glanceFit('Sample', 0, 22, true), { lines: 1, dense: false })
})

const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const cardMarkup = card.replace(/<script[\s\S]*?<\/script>/, '')

test('the Home card wraps the notice in the agreed hooks, as text only', () => {
  assert.deepEqual(compile(card, { filename: 'GroupCard.svelte', generate: 'client' }).warnings.map((warning) => warning.code), [])
  assert.ok(card.includes("group === 'notifications' ? noticeGlance(entries, $now, pinned) : null"))
  const glance = /\{:else if notice\?\.shown && fit\}([\s\S]*?)\{:else if movies\}/.exec(cardMarkup)?.[1]
  assert.ok(glance, 'the notice is one branch of the card, before the usual rows')
  for (const hook of ['notice-glance', 'notice-browsing', 'notice-paused']) {
    assert.equal(card.split(`data-testid="${hook}"`).length - 1, 1, hook)
    assert.ok(glance.includes(`data-testid="${hook}"`), hook)
  }
  // The words are the published text and nothing else, and the pause line says only what the publisher reports.
  assert.match(glance, /data-testid="notice-glance">\{notice\.shown\.text\}<\/span>/)
  assert.match(glance, /\{#if paused\}\s*<span[^>]*data-testid="notice-paused">Paused<\/span>/)
  assert.match(glance, /\{#if !notice\.live\}\s*<span data-testid="notice-browsing">/)
  assert.ok(card.includes('notice?.entry.notificationPaused === true'))
  // Text only: spans inside the card's one button, with no picture, action or link of its own.
  assert.deepEqual([...new Set([...glance.matchAll(/<([a-z][\w-]*)/g)].map((tag) => tag[1]))], ['span'])
  assert.doesNotMatch(glance, /\bon[a-z]+=|href|tabindex|role=|style=|url\(|\{@html/)
})

test('browsing on Home is kept in the card only: no timer, storage, request or command, and a tap still opens the detail', () => {
  assert.doesNotMatch(card, /Date\.now|setTimeout|setInterval|requestAnimationFrame|\bfetch\b|callService|import\((?!'\.\/TimerAlarm\.svelte'\))|localStorage|sessionStorage|\bsend\(|WebSocket/)
  assert.equal(cardMarkup.match(/<button\b/g)?.length, 1)
  assert.equal(card.match(/\bonclick=/g)?.length, 1)
  assert.ok(card.includes('if (entries.length > 0) detail.set({ title: label, group })'))
  // One gesture path serves both cards, and Arrange turns neither.
  assert.ok(card.includes('if (!step || mark === undefined || $arrange.on) return'))
  assert.ok(card.includes('if (notice) pinned = noticeTurn(notice, pinned, step)'))
  assert.ok(card.includes('else held = movieTurn(entries, $now, room, held, step, movieDeadline())'))
  assert.ok(card.includes('if (pinned && notice?.live !== false) pinned = null'))
  assert.equal(card.match(/\bontouchend=/g)?.length, 1)
  assert.equal(card.match(/\bonkeydown=/g)?.length, 1)
})

// Priority, lifetime and holding: what the deployed card shows or does, without its write path.

const MADE = NOW / 1000 - 600

function dated(text: string, active: boolean, createdAt: number, art?: string): Notice {
  return { text, active, priority: 50, createdAt, expiresAt: createdAt + 3600, ...(art && { art }) }
}

test('malformed metadata is left out and never costs the notice its text', () => {
  const good = { priority: 100, createdAt: MADE, expiresAt: MADE + 60 }
  assert.deepEqual(noticesOf(sensor([{ ...notice('Sample'), ...good, source_id: 'x' }])), [{ ...notice('Sample'), ...good }])
  for (const bad of [
    { priority: '100' }, { priority: 101 }, { priority: -1 }, { priority: 2.5 }, { priority: true }, { priority: null },
    { createdAt: MADE }, { expiresAt: MADE }, { createdAt: MADE, expiresAt: MADE - 1 }, { createdAt: '1', expiresAt: MADE },
    { createdAt: NaN, expiresAt: MADE }, { createdAt: MADE, expiresAt: Infinity }, { createdAt: MADE * 1000, expiresAt: MADE * 1000 },
  ]) assert.deepEqual(noticesOf(sensor([{ ...notice('Sample'), ...bad }])), [notice('Sample')], JSON.stringify(bad))
})

test('priority and lifetime are worded from what the publisher sent, or not at all', () => {
  assert.deepEqual([100, 50, 25, 10, 0, undefined].map(priorityText),
    ['Urgent', 'Standard priority', 'Low priority', 'Low priority', 'Low priority', ''])
  const at = (left: number) => lifetimeText({ ...notice('Sample'), createdAt: MADE, expiresAt: NOW / 1000 + left }, NOW)
  const made = `Created ${formatClock(MADE * 1000, NOW)} · `
  assert.deepEqual([7200, 5400, 3599, 60, 59, 0, -30].map(at), [
    '2h remaining', '1h 30m remaining', '59m remaining', '1m remaining', 'Under 1m remaining', 'Expired', 'Expired',
  ].map(words => made + words))
  assert.equal(lifetimeText(notice('Sample'), NOW), '')
})

test('two notices with the same words keep their own picture through a reorder', () => {
  const [first, second] = ['a'.repeat(32), 'b'.repeat(32)]
  const list = [dated('Same', true, MADE), dated('Same', false, MADE - 60), notice('Other')]
  const pin = pinAt(list, 1)
  assert.deepEqual(pin, { text: 'Same', index: 1, createdAt: MADE - 60 })
  const moved = [dated('New', true, MADE + 5), dated('Same', false, MADE, first), dated('Same', false, MADE - 60, second)]
  assert.equal(locate(moved, pin as Pin), 2)
  // Published again with a new time, the same words are still what was being read.
  assert.equal(locate([dated('Same', true, MADE + 90)], pin as Pin), 0)
})

test('a hold keeps the text on this display only, and reports a publisher pause apart from it', () => {
  const entry = sensor(THREE)
  const pin = holdPin(noticeSheet(entry, NOW))
  const rotated = sensor([notice('Sample one'), notice('Sample two'), notice('Sample three', true)])
  const held = noticeSheet(rotated, NOW, pin)
  assert.deepEqual([held.shown?.text, held.live, held.paused], ['Sample two', false, false])
  assert.equal(noticeSheet(sensor(THREE, { notificationPaused: true }), NOW).paused, true)
  assert.equal(noticeSheet(sensor(THREE, { notificationPaused: true, state: null }), NOW, pin).paused, false)
  assert.equal(holdPin(noticeSheet(sensor([notice('Sample only', true)]), NOW)), null)
  assert.equal(holdPin(noticeSheet(sensor(THREE, { state: 'unavailable' }), NOW)), null)
})

test('an empty feed says so, and an unavailable one never reads as empty', () => {
  assert.equal(noticeSheet(sensor(undefined, { state: '0 notifications', attributes: {} }), NOW).mode, 'empty')
  for (const state of ['2 notifications', 'error', null, 'unavailable']) {
    assert.equal(noticeSheet(sensor(undefined, { state, attributes: {} }), NOW).mode, 'generic', String(state))
  }
})

test('the detail sends nothing itself, leaves shared actions to a live epoch, and says which pause it reports', () => {
  assert.doesNotMatch(source.replaceAll("import.meta.env.VITE_PANEL_CONTROLS === '1'", ''), /cardRequest|toggle_pause|sendGranted|controls\b/i)
  assert.match(source, /\{#if import\.meta\.env\.VITE_PANEL_CONTROLS === '1' && controlled && epoch !== undefined\}[\s\S]{0,120}<NoticeActions/)
  assert.equal(source.match(/<NoticeActions/g)?.length, 1)
  assert.match(source, /\{#if sheet\.paused\}[\s\S]{0,120}Rotation paused/)
  assert.match(source, /data-testid="notice-hold" onclick=\{\(\) => place\(entry\.key, holdPin\(sheet\)\)\}/)
})
