import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { countdownSheets } from '../src/core/countdown-sheet.ts'
import { movieGlance } from '../src/core/movie-view.ts'
import { noticeCard } from '../src/core/notice-view.ts'
import { parseEntry } from '../src/core/view-model.ts'

const first = '0123456789abcdef01234567'
const second = 'b'.repeat(24)
const movie = { category: 'plex_movies', title: 'Snow', year: '1990', runtime: '90' }
const countdown = { title: 'Trip', text: '1D', target: '', active: true }
const notice = { text: 'Ready', active: true }

function sensor(group: string, rows: unknown[]) {
  const field = group === 'movies' ? 'movieRows' : group === 'countdown' ? 'countdowns' : 'notices'
  const raw = { group, kind: 'sensor', label: 'Sample', state: 'ok', attributes: {}, [field]: rows }
  const entry = parseEntry('sample', raw)
  assert.ok(entry)
  return entry
}

// The gateway names a picture with 24 lowercase hex digits, or not at all: its test_home_wire.py holds that contract.
// The one place that turns a name into an address checks it once more: `posters.test.ts`.
test('movie art stays in list order across remakes and gaps', () => {
  const entries = [sensor('movies', [
    { ...movie, art: first }, { ...movie, year: '2026', art: second },
    { ...movie, title: 'Sun' }, { ...movie, title: 'Rain', art: first },
    { ...movie, title: 'Wind' },
  ])]
  const shelf = movieGlance(entries, 0)?.shelf
  assert.equal(shelf?.label, 'Movies on Plex')
  assert.deepEqual(shelf?.rows?.map(row => row.title), ['Snow', 'Snow', 'Sun', 'Rain', 'Wind'])
  assert.deepEqual(shelf?.rows?.map(row => row.art), [first, second, undefined, first, undefined])
  assert.deepEqual(shelf?.rows?.slice(0, 2).map(row => row.year), ['1990', '2026'])
})

test('a chosen notice follows its own current revision through a publisher update', () => {
  const entries = (art: string) => [sensor('notifications', [
    { ...notice, art: first }, { text: 'Later', active: false, art },
  ])]
  const shown = (art: string, hold?: Parameters<typeof noticeCard>[2]) => {
    const card = noticeCard(entries(art), 0, hold)
    return card?.slides[card.at]
  }
  const hold = { key: 'sample', id: noticeCard(entries(second), 0)!.slides[1].id, until: 1 }
  assert.equal(shown(second)?.src, './assets/art/' + first)
  assert.equal(shown(second, hold)?.src, './assets/art/' + second)
})

test('the active countdown uses its own art and never borrows from another row', () => {
  const sheet = (active: boolean, art: string) => countdownSheets([sensor('countdown', [
    { ...countdown, active, art: first }, { ...countdown, title: 'Visit', active: !active, art },
  ])], 0)[0]
  assert.equal(sheet(true, second).active?.art, first)
  assert.equal(sheet(false, second).active?.art, second)
})

test('no picture the gateway may serve is too large for the client', () => {
  const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
  const served = [...read('../../gateway/panel_gateway/art_frame.py').matchAll(/max_output_bytes=([\d_]+)/g)].map(([, bytes]) => bytes)
  const [, photo] = /posters = pictures\(([\d_]+)\)/.exec(read('../src/core/posters.ts')) ?? []
  assert.match(read('../src/views/Photo.svelte'), /const store = yard \? pictures\(275_000, '\.\/assets\/yard\/', 0, true\) : posters\n/)
  const [, carousel] = /pictures\(([\d_]+), ''/.exec(read('../src/views/Carousel.svelte')) ?? []
  const [, notices] = /pictures\(([\d_]+), ''/.exec(read('../src/core/notice-view.ts')) ?? []
  const bytes = (text: string) => Number(text.replaceAll('_', ''))
  assert.deepEqual(served, ['48_000', '180_000', '64_000'])
  assert.equal(photo, '64_000')
  assert.ok(bytes(carousel) >= 64_000, carousel)
  // Notices keep the limit of their own, on Home and in the sheet.
  assert.equal(notices, served[1])
  for (const view of ['NoticeGlance', 'NoticeDetail']) assert.match(read(`../src/views/${view}.svelte`), /store=\{noticePictures\}/)
})
