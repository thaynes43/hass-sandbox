import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { iconBuild } from '../icon-sprite.ts'
import { hrefFor, resolveRoute, ROOMS } from '../src/core/router.ts'

const source = readFileSync(new URL('../src/shell/Icon.svelte', import.meta.url), 'utf8')
const { sprite } = iconBuild(source)
const paths = new Map([...sprite.matchAll(/<path id="([^"]+)" d="([^"]+)"/g)].map(([, id, d]) => [id, d]))

// One identifying stroke per Bubble symbol, in dock order. Uniqueness alone misses swapped icons.
const dock = [
  ['shed', 'greenhouse', 'M8 9l4-6 4 6'],
  ['front-yard', 'post-lamp', 'M7 8l2 7h6l2-7'],
  ['back-yard', 'grass', 'M12 20Q13 9 21 5'],
  ['driveway-garage', 'road-variant', 'M12 3v2m0 4v3m0 4v5'],
  ['entrance', 'coat-rack', 'M4 9a4 4 0 0 0 8 1'],
  ['kitchen-dining', 'countertop-outline', 'M6 10V6a3 3 0 0 1 6 0v1'],
  ['living-room', 'sofa-outline', 'M2 16v-4a2 2 0 0 1 4 0v2h12'],
  ['study-foyer', 'globe-model', 'M5 2.5a9.9 9.9 0 0 0 14 14'],
  ['primary', 'bed-king-outline', 'M7 12V8h10v4M12 8v4'],
  ['cloffice', 'desk', 'M13 11v8h7m-7-4h7'],
  ['kids-bedrooms', 'bunk-bed-outline', 'M3 9h18M3 18h18'],
  ['bed-bath-beyond', 'sleep', 'M15 2h7l-7 7h7'],
] as const

test('each room link resolves to its own UniFi Connect dock symbol', () => {
  assert.deepEqual(ROOMS.map(([slug]) => slug), dock.map(([slug]) => slug))
  const seen = new Set<string>()
  for (const [slug, symbol, stroke] of dock) {
    const route = resolveRoute(hrefFor(`rooms/${slug}`))
    assert.equal(route.slug, slug)
    const path = paths.get(`icon-${route.slug}`)
    assert.ok(path && path.includes(stroke), `${slug} should show ${symbol}`)
    assert.notEqual(path, paths.get('icon'))
    assert.ok(!seen.has(path), `${slug} reuses another dock icon`)
    seen.add(path)
  }
})
