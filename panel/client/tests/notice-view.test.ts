import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import {
  MAX_NOTICES,
  MAX_NOTICE_CHARS,
  holdPin,
  locate,
  noticeScale,
  noticeSheet,
  keyStep,
  noticesOf,
  pinAt,
  priorityText,
  stepPin,
  type NoticeEntry,
  type Pin,
} from '../src/core/notice-detail.ts'
import { noticeTile } from '../src/core/notice-tile.ts'
import {
  arrowStep,
  lifetimeText,
  noticeCard,
  type Notice,
  type NoticeHold,
} from '../src/core/notice-view.ts'
import { SWIPE_MIN_PX, swipeStep } from '../src/core/swipe.ts'
import { formatClock, parseEntry, type Entry } from '../src/core/view-model.ts'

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
  // Home has no field to edit, so its cards read the arrows alone.
  assert.deepEqual([arrowStep({ key: 'ArrowRight' }), arrowStep({ key: 'ArrowLeft' }), arrowStep({ key: 'ArrowLeft', altKey: true })], [1, -1, 0])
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
    '{#if sheets.length > 1}<h2 class="ell">{entry.label}</h2>{/if}',
    '<h2>{entry.label}</h2>',
    'data-testid="notice-live"',
    'data-testid="notice-lost"',
    'data-testid="notice-position"',
    'data-testid="notice-active"',
    'data-testid="notice-text"',
    'This is no longer reported.',
  ]) {
    assert.ok(source.includes(hook), hook)
  }
  // Both shapes of sheet keep the detail wrapper, and the generic one keeps the original reading.
  assert.equal(source.split('data-testid="detail-{entry.key}"').length - 1, 2)
  assert.ok(source.includes(`<p class="{reading.note ? 'full' : 'big'}">{reading.value}</p>`))
  assert.doesNotMatch(source, /setTimeout|setInterval|requestAnimationFrame|fetch\(|WebSocket|localStorage|sessionStorage|onMount/)
  assert.doesNotMatch(source, /https?:|\/\/[a-z]|<a\b|<img|\{@html|href=|\bsend\(|session\b|runtime\.ts/i)
  assert.equal(source.match(/\$effect\(/g)?.length, 1, 'one reactive cleanup for removed selections')
  // Hold, Back to live and OK are chips, and a chip is at least the 64px touch target. So are the steps here.
  assert.equal((source.match(/class="chip[ "]/g) ?? []).length, 3)
  assert.match(source, /\.notice :global\(\.deck-step\) \{\s*width: var\(--tap\);\s*height: var\(--tap\)/)
  // Turning is the carousel's, as on Home: a picture stays until the next one is ready. It never reaches the publisher.
  assert.match(source, /<Carousel \{slides\} at=\{sheet\.index\}[^]*?turn=\{\(_, to\) => \{ if \(to\) place\(entry\.key, pinAt\(sheet\.notices, slides\.indexOf\(to\)\)\) \}\}>/)
  assert.doesNotMatch(source, /Photo|swipeStep/)
  // The words leave a vertical move to the page, so a long notice scrolls.
  assert.match(source, /\.words \{[^}]*touch-action: pan-y/)
  assert.match(source, /class="words scroll" class:alone=\{!notice\?\.art\}/)
})

// The Home card: slides of the carousel, and a reader's place among them.

const text = (entries: readonly Entry[], hold?: NoticeHold | null, last?: string, now = NOW) => {
  const card = noticeCard(entries, now, hold, last)
  return card?.slides[card.at].text
}

/** The hold a reader's turn to one position leaves, as the card makes it. */
function chosen(entry: Entry, index: number, until = NOW + 600_000): NoticeHold {
  const slide = noticeCard([entry], NOW)?.slides[index]
  assert.ok(slide)
  return { key: entry.key, id: slide.id, until }
}

test('the Home card follows the text on the display, from the first list that has one', () => {
  assert.equal(text([sensor(THREE)]), 'Sample two')
  assert.equal(text([sensor([notice('Sample one'), notice('Sample two'), notice('Sample three', true)])]), 'Sample three')
  const second = sensor([notice('Sample four', true)], { key: 'notice_002' })
  for (const first of [sensor(), sensor([]), sensor(THREE, { state: 'unavailable' })]) {
    assert.equal(noticeCard([first, second], NOW)?.entry.key, 'notice_002')
  }
  assert.equal(noticeCard([sensor(THREE), second], NOW)?.entry.key, 'notice_001')
  assert.equal(noticeCard([], NOW), null)
})

test('a count, a status word or an unlisted place is never a slide', () => {
  // The publisher is on a notice the gateway withheld, so none of the listed ones is active.
  const withheld = sensor([notice('Sample one'), notice('Sample two'), notice('Sample three')], { state: '4 notifications' })
  const card = noticeCard([withheld], NOW)
  assert.deepEqual(card?.slides.map((slide) => slide.text), ['Sample one', 'Sample two', 'Sample three'])
  assert.equal(card?.activeAt, -1)
  // The card stays on what it showed before, and starts at the first when it showed nothing.
  assert.equal(text([withheld], null, card?.slides[2].key), 'Sample three')
  assert.equal(text([withheld]), 'Sample one')
  for (const state of ['4 notifications', '0 notifications', 'on', 'error', 'unavailable', null]) {
    for (const list of [undefined, []]) {
      const [slide, ...rest] = noticeCard([sensor(list, { state })], NOW)?.slides ?? []
      assert.deepEqual(rest, [])
      assert.equal(slide.notice, undefined)
      assert.ok(['No new notifications', 'Notifications unavailable', 'Nothing to show right now'].includes(slide.text), slide.text)
    }
  }
})

test('a list with one unreadable notice never reaches the card', () => {
  const parsed = (notices: unknown) => parseEntry('notice_001', { ...sensor(notices), attributes: {} }, new Set(['notifications']))
  assert.equal(parsed(THREE)?.notices?.length, 3)
  for (const wrong of [notice(''), notice('   '), { text: 7, active: true }, { text: 'Sample' }, notice('Sample four', true), null]) {
    const entry = parsed([...THREE, wrong])
    assert.ok(entry)
    assert.equal(entry.notices, undefined, JSON.stringify(wrong))
    assert.equal(noticeCard([entry], NOW)?.slides[0].notice, undefined)
  }
})

test('with nothing to show the card has the idle picture, and only an empty list reads as no notifications', () => {
  const idleArt = 'c'.repeat(24)
  const idle = (state: string | null, art?: string) => noticeCard([sensor([], { state, ...(art && { idleArt: art }) })], NOW)?.slides[0]
  assert.equal(idle('0 notifications', idleArt)?.src, './assets/art/' + idleArt)
  assert.equal(idle('0 notifications', idleArt)?.text, 'No new notifications')
  assert.equal(idle('2 notifications', idleArt)?.text, 'Nothing to show right now')
  assert.equal(idle('unavailable')?.text, 'Notifications unavailable')
  assert.equal(idle('0 notifications')?.src, undefined)
  // A new idle picture is another slide, so it glides in and the old one stays until it is ready.
  assert.notEqual(idle('0 notifications', idleArt)?.key, idle('0 notifications', 'd'.repeat(24))?.key)
})

test('every slide has its own key, which changes with its words, time or picture', () => {
  const keys = (list: Notice[]) => noticeCard([sensor(list)], NOW)?.slides.map((slide) => slide.key) ?? []
  assert.equal(new Set(keys([notice('Same', true), notice('Same'), notice('Same')])).size, 3)
  const [base] = keys([dated('Same', true, MADE, 'a'.repeat(24))])
  for (const other of [dated('Other', true, MADE, 'a'.repeat(24)), dated('Same', true, MADE + 1, 'a'.repeat(24)),
    dated('Same', true, MADE, 'b'.repeat(24))]) assert.notEqual(keys([other])[0], base)
  assert.equal(keys([dated('Same', false, MADE, 'a'.repeat(24))])[0], base, 'the rotation itself never remounts a picture')
})

test('the notice chosen on Home stays through rotation, growth and reordering, for ten minutes', () => {
  const hold = chosen(sensor(THREE), 2)
  const rotated = [sensor([notice('Sample one', true), notice('Sample two'), notice('Sample three')])]
  const grown = [sensor([notice('Sample zero'), notice('Sample one'), notice('Sample two'), notice('Sample three'), notice('Sample four', true)])]
  for (const entries of [rotated, grown]) {
    assert.equal(text(entries, hold), 'Sample three')
    assert.equal(noticeCard(entries, NOW, hold)?.held, true)
    // Then the card follows the display again.
    assert.equal(noticeCard(entries, hold.until, hold)?.held, false)
  }
  assert.equal(text(rotated, hold, undefined, hold.until), 'Sample one')
  assert.equal(text(grown, hold, undefined, hold.until), 'Sample four')
})

test('a choice survives its picture arriving, and tells two notices with the same words apart', () => {
  const twins = [dated('Same', true, MADE), dated('Same', false, MADE + 60), dated('Same', false, MADE + 60)]
  for (const index of [1, 2]) {
    const hold = chosen(sensor(twins), index)
    const drawn = twins.map((item) => ({ ...item, art: 'a'.repeat(24) }))
    const card = noticeCard([sensor(drawn)], NOW, hold)
    assert.deepEqual([card?.at, card?.held], [index, true])
    assert.notEqual(card?.slides[index].key, noticeCard([sensor(twins)], NOW)?.slides[index].key, 'the picture is a new slide')
  }
})

test('a choice survives a filtered active row or an earlier sensor becoming active', () => {
  const selected = sensor(THREE, { key: 'notice_002' })
  const hold = chosen(selected, 2)
  const filtered = sensor([notice('Sample three')], { key: selected.key })
  const earlier = sensor(THREE)
  for (const entries of [[filtered], [earlier, selected], [earlier, filtered]]) {
    assert.equal(noticeCard(entries, NOW, hold)?.entry.key, selected.key)
    assert.equal(text(entries, hold), 'Sample three')
  }
  assert.equal(noticeCard([earlier, { ...filtered, state: null }], NOW, hold)?.entry.key, earlier.key)
})

test('a chosen notice that is no longer listed gives way to the display', () => {
  const hold = chosen(sensor(THREE), 2)
  const gone = noticeCard([sensor([notice('Sample one'), notice('Sample two', true), notice('Sample five')])], NOW, hold)
  assert.equal(gone?.held, false)
  assert.equal(gone?.slides[gone.at].text, 'Sample two')
  // The same words under another sensor are not the reader's place.
  assert.equal(noticeCard([sensor(THREE, { key: 'notice_002' })], NOW, hold)?.held, false)
  assert.equal(noticeCard([sensor([])], NOW, hold)?.held, false)
})

test('the publisher pause is reported apart from a hold, and the entries are only read', () => {
  const entries = Object.freeze([Object.freeze(sensor(Object.freeze(THREE.map((item) => Object.freeze(item))), { notificationPaused: true }))])
  const before = JSON.stringify(entries)
  const card = noticeCard(entries, NOW)
  assert.deepEqual([card?.paused, card?.held, card?.activeAt, card?.at], [true, false, 1, 1])
  assert.equal(JSON.stringify(entries), before)
})

test('a press keeps the session it was made in, however long it waits', async () => {
  const sent: (number | undefined)[] = []
  let answer = () => {}
  const share = noticeTile((_, epoch) => {
    sent.push(epoch)
    return new Promise<void>((resolve) => { answer = resolve })
  })
  const settle = async () => { for (let turn = 0; turn < 8; turn += 1) await Promise.resolve() }
  void share(4).play()
  const waiting = share(4).clear(notice('Sample one'))
  void share(5).play()
  await settle()
  answer()
  await settle()
  answer()
  assert.equal(await waiting, '')
  await settle()
  assert.deepEqual(sent, [4, 4, 5], 'one queue for all, each with its own session')
})

test('shared actions go one at a time, only the last of several quick turns is sent, and none is repeated', async () => {
  const sent: Record<string, unknown>[] = []
  let answer: (() => void) | undefined
  const faults: string[] = []
  const tile = noticeTile((body) => {
    sent.push(body)
    return new Promise((resolve, reject) => { answer = () => faults.length ? reject(new Error(faults[0])) : resolve({}) })
  })()
  const settle = async () => {
    for (let turn = 0; turn < 8; turn += 1) await Promise.resolve()
    answer?.()
    for (let turn = 0; turn < 8; turn += 1) await Promise.resolve()
  }
  void tile.show(notice('Sample one'))
  await settle()
  answer = undefined
  assert.deepEqual(sent, [{ op: 'show', text: 'Sample one', createdAt: null }])

  sent.length = 0
  for (const words of ['Sample one', 'Sample two', 'Sample three']) void tile.show({ ...notice(words), createdAt: 7 })
  await settle()
  await settle()
  assert.deepEqual(sent, [{ op: 'show', text: 'Sample three', createdAt: 7 }], 'turns that were passed over are not sent')

  // Play and dismiss drop a turn that is still waiting.
  sent.length = 0
  void tile.show(notice('Sample one'))
  void tile.play()
  const cleared = tile.clear({ ...notice('Sample two'), createdAt: 9 })
  for (let turn = 0; turn < 3; turn += 1) await settle()
  assert.deepEqual(sent, [{ op: 'pause', paused: false }, { op: 'clear', text: 'Sample two', createdAt: 9 }])
  assert.equal(await cleared, '')

  // A refusal is worded for the reader. It neither blocks the queue nor is tried again.
  sent.length = 0
  faults.push('conflict')
  const refused = tile.clear(notice('Sample two'))
  await settle()
  assert.match(await refused, /display changed first/)
  assert.equal(sent.length, 1)
})

const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const glance = readFileSync(new URL('../src/views/NoticeGlance.svelte', import.meta.url), 'utf8')

test('Home shows notices only through the carousel, never through the generic rows', () => {
  for (const [filename, code] of [['GroupCard.svelte', card], ['NoticeGlance.svelte', glance]]) {
    assert.deepEqual(compile(code, { filename, generate: 'client' }).warnings.map((warning) => warning.code), [])
  }
  assert.match(card, /\{:else if group === 'notifications' && entries\.length && !\$arrange\.on\}\s*<NoticeGlance data-testid="group-notifications"/)
  assert.doesNotMatch(card + glance, /browsing/i)
  // The request code loads with a tap, never at start, and never on a viewer.
  assert.match(glance, /const acts = \$derived\(import\.meta\.env\.VITE_PANEL_CONTROLS === '1' && \$homeActs\)/)
  assert.equal(glance.split("'../core/notice-share.ts'").length - 1, 2, 'its type and one import')
  assert.match(glance, /const sender = import\.meta\.env\.VITE_PANEL_CONTROLS === '1' \? firstTouch\(\(\) => import\('\.\.\/core\/notice-share\.ts'\), \(\) => \{\}\) : undefined\n/)
  assert.match(glance, /if \(!acts\) return\n\s+const epoch = tileEpoch\(\)\n\s+return sender\?\.press\(\(\{ share \}\) => act\(share\(epoch\)\), \(\) => tileEpoch\(\) === epoch\)\n/)
  assert.doesNotMatch(/\$effect\(\(\) => \{[^]*?\n {2}\}\)/.exec(glance)?.[0] ?? 'share', /share|import/)
  assert.doesNotMatch(glance, /card-actions|tileRequest/)
  assert.match(glance, /\{#if acts && slide\?\.notice\}[\s\S]*data-testid="notice-clear"/)
  // The notice is bound when the finger lands, and one that has only just come up asks for a second tap.
  assert.match(glance, /onpointerdown=\{\(\) => \{ sender\?\.wake\(\); aim = !card\.held && Date\.now\(\) - turned < SETTLE_MS \? undefined : slide \}\} onclick=\{dismiss\}/)
  const waits = readFileSync(new URL('../src/views/Carousel.svelte', import.meta.url), 'utf8')
  // A picture that hangs holds a new notice's words back for three seconds, and then no longer.
  assert.match(waits, /const due = \$derived\(goal\?\.key !== shown\?\.key \? goal\?\.key : undefined\)\n\s+\$effect\(\(\) => \{\n\s+const key = due\n\s+const timer = setTimeout\(\(\) => \(late = key\), 3000\)/)
  // An arrow counts from the slide on screen while the publisher's own turn still waits for its picture.
  assert.match(waits, /function ask\(step: 1 \| -1, from = asked \|\| coming \? at : here\(\)\): void \{/)
  // A tap that came too soon holds the notice on this display alone, so no other stays paused after it.
  assert.match(glance, /if \(!to\) \{\n[^\n]*\n\s+choose\(slide, true\)\n/)
  assert.match(glance, /if \(!alone\) void share\(\(tile\) => tile\.show\(to\.notice!\)\)\n/)
  // Words and buttons go by the slide the carousel reports on screen, not by the publisher's, whose picture can be late.
  assert.match(glance, /let slide: NoticeSlide \| undefined = \$state\.raw\(\)/)
  assert.match(glance, /if \(next\.key !== last\) turned = Date\.now\(\)\n\s+slide = next\n/)
  assert.match(glance, /<Carousel [^]*?\{seen\}/)
  assert.doesNotMatch(glance, /slides\[card\.at\]/)
  const deck = readFileSync(new URL('../src/views/Carousel.svelte', import.meta.url), 'utf8')
  assert.equal(deck.split('seen?.(').length - 1, 2)
  assert.match(deck, /\} else if \(ready\(goal\)\) \{\n\s+const next = coming = goal\n\s+seen\?\.\(next\)/, 'only once its picture is ready')
  // A key press names the notice on screen, never one a finger left behind.
  assert.match(glance, /const to = event\.detail \? aim : slide\n/)
  assert.doesNotMatch(glance, /setTimeout|setInterval|\bfetch\b|localStorage|sessionStorage|href|url\(|\{@html/)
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
  assert.match(source, /\{:else if sheet\.paused\}[\s\S]{0,120}Rotation paused/)
  assert.match(source, /data-testid="notice-hold" onclick=\{\(\) => place\(entry\.key, holdPin\(sheet\)\)\}/)
})
