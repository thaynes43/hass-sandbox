import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { localDay, previewCue, type HomeAgenda } from '../src/core/agenda.ts'
import { readView } from '../src/core/view-model.ts'

// The days, the order and the words of the card are the gateway's, and so are their tests.
const card: HomeAgenda = {
  days: [
    { iso: '2026-12-07', name: 'Mon', number: 7, today: true, rows: [
      { key: 'item_1', label: 'Family', title: 'Made-up breakfast', when: '9 – 10 AM', short: '9 AM', tone: 'idle', at: 0 },
      { key: 'item_2', label: 'Hot tub', title: 'Made-up filter', when: 'All day', short: 'All day', tone: 'on', at: 1 },
    ] },
  ],
  events: 3, down: '', partial: false,
}
const row = (more: object) => ({ label: 'Family', group: 'calendar', kind: 'calendar', state: 'off', attributes: {}, ...more })

test('the card says how many events it does not show, and more than that when the gateway left some out', () => {
  assert.equal(previewCue(card, 3), 'Open')
  assert.equal(previewCue(card, 2), '1 more this week')
  assert.equal(previewCue(card, 0), '3 more this week')
  assert.equal(previewCue({ ...card, partial: true }, 2), '1+ more this week')
  // A calendar without a reading is named on the card, not counted.
  assert.equal(previewCue({ ...card, days: [], events: 0, down: 'School' }, 0), 'Open')
})

test('the card comes with one of the calendar entries, and one of another shape costs only itself', () => {
  const { byGroup, skipped } = readView('home', { item_1: row({ agenda: card }), item_2: row({}) })
  assert.deepEqual([skipped, byGroup.calendar.map(({ agenda }) => agenda)], [0, [card, undefined]])
  for (const agenda of [null, 'x', [], {}, { days: [{}] }, { days: [{ rows: [{ title: 1 }] }] }]) {
    const read = readView('home', { item_1: row({ agenda }) })
    assert.deepEqual([read.skipped, read.byGroup.calendar.map((entry) => 'agenda' in entry)], [0, [false]], JSON.stringify(agenda))
  }
})

test('a gateway of an earlier version sends no card, and the panel says where the calendar is', () => {
  const view = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
  assert.match(view, /\{:else if entries\.some\(\(\{ kind \}\) => kind === 'calendar'\)\}\s+<!--[^>]+-->\s+<span class="reading muted">Tap to see the calendar<\/span>/)
  assert.doesNotMatch(view, /homeAgenda/)
})

test("a day is the household's, wherever the panel stands", () => {
  // 11:30 PM on December 7 and half past midnight on December 8 in New York.
  const [late, early] = ['2026-12-08T04:30:00Z', '2026-12-08T05:30:00Z'].map((time) => localDay(Date.parse(time)))
  assert.deepEqual([late * 86_400_000, early - late], [Date.parse('2026-12-07'), 1])
})
