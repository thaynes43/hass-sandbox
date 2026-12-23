import assert from 'node:assert/strict'
import test from 'node:test'
import { countdownSheets } from '../src/core/countdown-view.ts'
import { movieGlance, movieTurn } from '../src/core/movie-view.ts'
import { noticeGlance, noticeTurn } from '../src/core/notice-view.ts'
import { parseEntry } from '../src/core/view-model.ts'

const first = '0123456789abcdef01234567'
const second = 'b'.repeat(24)
const movie = { category: 'plex_movies', title: 'Snow', year: '1990', runtime: '90' }
const countdown = { title: 'Trip', text: '1D', target: '', active: true }
const notice = { text: 'Ready', active: true }

function sensor(group: string, rows: unknown[]) {
  const field = group === 'movies' ? 'movieRows' : group === 'countdown' ? 'countdowns' : 'notices'
  const raw = { group, kind: 'sensor', label: 'Sample', state: 'ok', attributes: {}, [field]: rows }
  const entry = parseEntry('sample', raw, new Set([group]))
  assert.ok(entry)
  return entry
}

test('only a 24-digit lowercase hex revision accompanies row text, and no other image fields pass through', () => {
  for (const art of [first, undefined, null, [first], { url: first }, first.toUpperCase(), first.slice(1), first + '0', first + '\n', '/art/' + first]) {
    const raw = { art, url: 'https://example.invalid/test', path: '/extra' }
    const expected = art === first ? { art } : {}
    assert.deepEqual(sensor('movies', [{ ...movie, ...raw }]).movieRows, [{ ...movie, ...expected }])
    assert.deepEqual(sensor('countdown', [{ ...countdown, ...raw }]).countdowns, [{ ...countdown, ...expected }])
    assert.deepEqual(sensor('notifications', [{ ...notice, ...raw }]).notices, [{ ...notice, ...expected }])
  }
})

test('movie art stays in page order across remakes and gaps', () => {
  const entries = [sensor('movies', [
    { ...movie, art: first }, { ...movie, year: '2026', art: second },
    { ...movie, title: 'Sun' }, { ...movie, title: 'Rain', art: first },
    { ...movie, title: 'Wind' },
  ])]
  assert.deepEqual(movieGlance(entries, 0, 3)?.rows.map(row => row.art), [first, second])
  const page = movieTurn(entries, 0, 3, null, 1)
  const middle = movieGlance(entries, 0, 3, page)
  assert.deepEqual(middle?.rows.map(row => row.title), ['Sun', 'Rain'])
  assert.deepEqual(middle?.rows.map(row => row.art), [undefined, first])
  const last = movieGlance(entries, 0, 3, movieTurn(entries, 0, 3, page, 1))
  assert.deepEqual(last?.rows, [{ ...movie, title: 'Wind' }])
  assert.deepEqual([last?.label, last?.page, last?.pages], ['Movies on Plex', 2, 3])
  assert.deepEqual(movieGlance(entries, 0, 3)?.rows.map(row => row.year), ['1990', '2026'])
})

test('a browsed notice follows its own current revision through a publisher update', () => {
  const entries = (art: string) => [sensor('notifications', [
    { ...notice, art: first }, { text: 'Later', active: false, art },
  ])]
  const live = noticeGlance(entries(second), 0)
  assert.ok(live)
  assert.equal(live.shown?.art, first)
  const hold = noticeTurn(live, null, 1)
  assert.equal(noticeGlance(entries(second), 0, hold)?.shown?.art, second)
  assert.deepEqual(noticeGlance(entries('/bad'), 0, hold)?.shown, { text: 'Later', active: false })
})

test('the active countdown uses its own art and never borrows from another row', () => {
  const sheet = (active: boolean, art: string) => countdownSheets([sensor('countdown', [
    { ...countdown, active, art: first }, { ...countdown, title: 'Visit', active: !active, art },
  ])], 0)[0]
  assert.equal(sheet(true, second).active?.art, first)
  assert.equal(sheet(false, second).active?.art, second)
  assert.equal(sheet(false, '/bad').active?.art, undefined)
})
