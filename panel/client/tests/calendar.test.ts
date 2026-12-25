import assert from 'node:assert/strict'
import test from 'node:test'
import { attributeRows } from '../src/core/attribute-rows.ts'
import { sheetReading } from '../src/core/sheet-words.ts'
import { readView } from '../src/core/view-model.ts'

function calendar(state: string | null, start?: string | number) {
  return {
    label: 'Test calendar',
    group: 'calendar',
    kind: 'calendar',
    state,
    attributes: start === undefined ? {} : { start_time: start },
  }
}

test('calendar displays unreadable starts as sent and preserves all-day dates and availability', () => {
  const invalid = '2031-02-29T08:00:00Z'
  const now = Date.parse('2031-03-01T08:00:00Z')
  const { byGroup } = readView('home', {
    invalid: { ...calendar('off', invalid), facts: [['Starts', invalid]] },
    date_only: calendar('off', '2031-12-14'),
    no_start: calendar('off', '  '),
    active: calendar('on'),
    unavailable: calendar('unavailable', '2031-03-01T08:00:00Z'),
  })
  const words = Object.fromEntries(byGroup.calendar.map((entry) => [entry.key, sheetReading(entry, now).value]))
  assert.deepEqual(words, {
    active: 'Now', date_only: '2031-12-14', invalid, no_start: 'No start reported', unavailable: 'Unavailable',
  })
  assert.deepEqual(attributeRows(byGroup.calendar.find(({ key }) => key === 'invalid')!, now), [['Starts', invalid]])
})
