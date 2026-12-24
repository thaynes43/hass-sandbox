import assert from 'node:assert/strict'
import { test } from 'node:test'
import { fitRoom, HEAD, MIN_STEP, planRoom, spans, type RoomPlan } from '../src/core/room-plan.ts'

interface Section { id: string; label: string; entries: { key: string; label: string }[] }
/** Each area is its heading and a tile per character: `x`, or `S` for one that takes two rows, a shade with buttons or a graph. */
const room = (...areas: [label: string, tiles: string][]): Section[] => areas.map(([label, tiles], i) => ({
  id: label === '' ? 'overview' : label === 'Scenes' ? 'scenes' : `area${i}`, label: label || 'Overview',
  entries: Array.from(tiles, (tile, n) => ({ key: `${tile}${i}_${n}`, label: `${label} ${n}` })),
}))
const tall = (entry: { key: string }) => entry.key.startsWith('S')
const plan = (slug: string, sections: Section[], height: number) => planRoom(slug, sections, height, tall)

/** The rooms as the original groups them. */
const ROOMS: Record<string, Section[]> = {
  'kitchen-dining': room(['', 'xSxS'], ['Kitchen', 'xxxxxxx'], ['Dining', 'xxxxx']),
  'living-room': room(['', 'xSxx'], ['Living Room', 'xxxxxxxx']),
  'study-foyer': room(['', 'xS'], ['Foyer', 'xxx'], ['Upstairs Foyer', 'xxxx'], ['Study', 'xxxxxxx']),
  primary: room(['', 'xxSxxx'], ['Primary Bedroom', 'xxxxxxxx'], ['Primary Bathroom', 'xxxxxSx'], ['Primary Hallway', 'xx'], ['Primary Closet', 'x']),
  'kids-bedrooms': room(['', 'SS'], ['Blue Room', 'xxxxxxx'], ['Pink Room', 'xxxxxxx']),
  'bed-bath-beyond': room(['', 'xxxxx'], ['Kids Bathroom', 'xxxS'], ['Laundry Room', 'x'], ['White Room', 'xxSxx']),
  entrance: room(['Entrance', 'xx'], ['First Floor Bathroom', 'xxxxS'], ['Mudroom', 'xxxx']),
  'driveway-garage': room(['Garage', 'xxxxx'], ['Driveway', 'x']),
  cloffice: room(['', 'xxxS']),
  'back-yard': room(['', 'xxxx']),
  shed: room(['', 'SxSx'], ['Lights, Door & Fan', 'xxSx']),
}
const labels = (result: RoomPlan<Section>) => result.bands.map(band => band.map(side => side.map(bank => bank.section.label)))
const height = (result: RoomPlan<Section>) => result.bands.reduce((sum, band) => sum + Math.max(...band.map(side =>
  side.reduce((n, bank) => n + bank.rows * result.step + (bank.headed ? result.head : 0), 0))), 0)

test('every room shows all its tiles at once on both displays, with rows of at least 48 px and no needless gap', () => {
  // The space under the header at 1920x1080 and at 1280x720.
  for (const [window, roomy] of [[870, 72], [556, MIN_STEP]]) {
    for (const [slug, sections] of Object.entries(ROOMS)) {
      const result = plan(slug, sections, window)
      const name = `${slug} at ${window}: ${result.step}`
      assert.equal(result.head, HEAD, name + ' must not scroll')
      assert.ok(Number.isInteger(result.step) && result.step >= roomy, name)
      assert.equal(result.height, height(result), name)
      assert.ok(result.height <= window, name)
      // One step more would not have fitted, unless a tile is as large as it should get.
      assert.ok(result.step === Math.floor(window * .27) || height({ ...result, step: result.step + 1 }) > window, name + ' leaves room unused')
    }
  }
})

test('a speaker keeps its second row until the room would scroll for it alone', () => {
  const speaker = (entry: { key: string }) => entry.key.startsWith('P')
  const both = (entry: { key: string }) => tall(entry) || speaker(entry)
  const fit = (sections: Section[], height: number) => fitRoom('primary', sections, height, both, speaker)
  const full = room(['', 'PxSxxx'], ['Primary Bedroom', 'xxxxxxxx'], ['Primary Bathroom', 'PxxxxSx'], ['Primary Hallway', 'xx'], ['Primary Closet', 'x'])
  const spansOf = (result: RoomPlan<Section>) => result.bands.flat(2).flatMap(bank => bank.section.entries.map((entry, n) => [entry.key[0], bank.spans[n]] as const))
  const roomy = fit(full, 870)
  assert.deepEqual(roomy, planRoom('primary', full, 870, both), 'with room for it nothing changes')
  assert.ok(spansOf(roomy).filter(([kind]) => kind === 'P').every(([, span]) => span === 2))
  const close = fit(full, 540)
  assert.equal(planRoom('primary', full, 540, both).height, 0, 'with both rows it would scroll')
  assert.ok(close.height > 0 && close.height <= 540, 'so it does not')
  assert.deepEqual(close, planRoom('primary', full, 540, tall), 'and the shade keeps its own')
  // A room that scrolls anyway hides nothing of a speaker.
  assert.deepEqual(fit(full, 200), planRoom('primary', full, 200, both))
})

test('areas stand where the original has them', () => {
  assert.deepEqual(labels(plan('entrance', ROOMS.entrance, 870)), [[['Entrance', 'First Floor Bathroom'], ['Mudroom']]])
  assert.deepEqual(labels(plan('study-foyer', ROOMS['study-foyer'], 870)), [[['Overview']], [['Foyer', 'Upstairs Foyer'], ['Study']]])
  assert.deepEqual(labels(plan('primary', ROOMS.primary, 870)),
    [[['Overview']], [['Primary Bedroom', 'Primary Hallway'], ['Primary Bathroom', 'Primary Closet']]])
  assert.deepEqual(labels(plan('bed-bath-beyond', ROOMS['bed-bath-beyond'], 870)), [[['Overview']], [['Kids Bathroom', 'Laundry Room'], ['White Room']]])
  const cols = (slug: string) => plan(slug, ROOMS[slug], 870).bands.map(band => band.map(side => side[0].cols))
  assert.deepEqual(cols('kitchen-dining'), [[4], [2, 2]])
  assert.deepEqual(cols('living-room'), [[4], [3]])
  assert.deepEqual(cols('primary'), [[4], [2, 2]])
  assert.deepEqual(cols('shed'), [[2], [2]])
})

test('an extra section, such as scenes with no shade tile, does not disturb the columns', () => {
  const sections = [...ROOMS.entrance, ...room(['Scenes', 'xxx'])]
  assert.deepEqual(labels(plan('entrance', sections, 870)), [[['Entrance', 'First Floor Bathroom'], ['Mudroom']], [['Scenes']]])
  // With the whole right side hidden the left one takes the width instead of half of it.
  const left = plan('entrance', ROOMS.entrance.slice(0, 2), 870)
  assert.deepEqual(labels(left), [[['Entrance']], [['First Floor Bathroom']]])
  assert.deepEqual(left.bands.map(band => band[0][0].cols), [4, 4])
})

test('a room that cannot fit scrolls by whole rows, headings included', () => {
  const long = room(['', 'x'.repeat(12)], ['Kitchen', 'x'.repeat(30)], ['Dining', 'x'.repeat(30)])
  const result = plan('kitchen-dining', long, 556)
  assert.deepEqual([result.step, result.head, result.height], [MIN_STEP, MIN_STEP, 0])
  assert.deepEqual([plan('shed', [], 0).step, plan('shed', ROOMS.shed, 0).step], [MIN_STEP, MIN_STEP], 'before the sheet is measured')
})

test('a tall tile leaves no hole beside it', () => {
  const at = (tiles: string, cols: number) => spans(Array.from(tiles, tile => tile === 'S'), cols)
  assert.deepEqual(at('xSxS', 4), { spans: [2, 2, 2, 2], rows: 2 }, 'its neighbors grow with it')
  assert.deepEqual(at('xxxS', 2), { spans: [1, 1, 2, 2], rows: 3 })
  assert.deepEqual(at('xxxxxSx', 2), { spans: [1, 1, 1, 1, 1, 2, 1], rows: 4 }, 'the next tile fills the space beside it')
  assert.deepEqual(at('xxSxxx', 3), { spans: [1, 1, 2, 1, 1, 1], rows: 3 })
  assert.deepEqual(at('xxSxxx', 4), { spans: [1, 1, 2, 2, 1, 1], rows: 2 }, 'the last places of the second row belong to the tile above')
  assert.deepEqual(at('SxSx', 2), { spans: [2, 2, 2, 2], rows: 4 }, 'each graph stays beside its switch')
  assert.deepEqual(at('xxSxx', 2), { spans: [1, 1, 2, 1, 1], rows: 3 })
  assert.deepEqual(at('xxxxx', 2), { spans: [1, 1, 1, 1, 1], rows: 3 })
  assert.deepEqual(at('', 2), { spans: [], rows: 0 })
})
