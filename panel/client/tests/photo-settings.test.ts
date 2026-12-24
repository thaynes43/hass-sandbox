import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { same, type Config, type Settings } from '../src/core/photo-settings.ts'
import { parseEntry } from '../src/core/view-model.ts'

// Every value below is made up for the test. Nothing here is household data.

const LAST = '2031-01-06T17:00:00Z'
const name = (n: number) => n.toString(16).padStart(24, '0')
const MODEL: Settings = {
  config: {
    filters: [{ name: 'Beach Days', selection: 'all_photos' }], num_photos: 20, update_interval_minutes: 30, people_cutoff: 1,
    show_favorite_people_only: false, favorite_people: [], location_aliases: {}, download_quality: 'preview',
  },
  revision: 'a'.repeat(64), viewer: { paused: false, interval: 30, resume: 600 }, status: 'idle',
  fetched: { at: LAST, text: '“Beach Days” · 20 photos' }, active: 0, people: [], albums: [], empty: [],
}

function entry(key: string, state: string, more: Record<string, unknown>) {
  const found = parseEntry(key, { label: `Test ${key}`, group: 'photos', kind: 'sensor', state, attributes: {}, ...more })
  assert.ok(found)
  return found
}

const fetcher = entry('fetcher', 'idle', { lastFetch: LAST, lastFetchCount: 20 })
const frame = (rail?: unknown) => entry('frame', 'playing', { photoRevision: name(3), photoRail: rail })

/** The sheet's own server render once its settings are here. The frame and the editors are stand-ins. */
async function drawn(entries: readonly unknown[], state: Record<string, unknown> = {}, fresh = true): Promise<string> {
  let source = readFileSync(new URL('../src/views/PhotoSettings.svelte', import.meta.url), 'utf8')
  for (const [of, value] of Object.entries({ model: MODEL, draft: MODEL.config, ...state })) {
    const start = new RegExp(`(let ${of} = \\$state\\.raw(?:<[^>]*>)?)\\([^)]*\\)`)
    assert.match(source, start)
    source = source.replace(start, (_, head: string) => `${head}(${JSON.stringify(value)})`)
  }
  const answered = '$derived((void keys, false))'
  assert.equal(source.split(answered).length, 2)
  source = source.replace(answered, `$derived((void keys, ${fresh}))`)
  const { js } = compile(source, { filename: 'PhotoSettings.svelte', generate: 'server' })
  const code = js.code
    .replace(/import (\w+) from '[^']*\/(\w+)\.svelte'/g, (_, of: string, file: string) => `const ${of} = (out) => out.push('[${file}]')`)
    .replace(/from '[^']*\/runtime\.ts'/, () => `from 'data:text/javascript,const none = { subscribe: (run) => { run(null); return () => {} } }; export const detail = none; export const themeOpen = none; const live = { epoch: 1, phase: "live", available: true, stale: false }; export const session = { state: { subscribe: (run) => { run(live); return () => {} } } }'`)
    .replace(/from '(svelte[^']*)'/g, (_, of: string) => `from '${import.meta.resolve(of)}'`)
    .replace(/from '(\.\.\/core\/[^']*)'/g, (_, of: string) => `from '${new URL(of, new URL('../src/views/', import.meta.url)).href}'`)
  const module = await import(`data:text/javascript,${encodeURIComponent(code)}`) as { default: Component<Record<string, unknown>> }
  return render(module.default, { props: { entries, keys: { epoch: 1, back: false }, visible: true, show: () => {} } }).body.replaceAll(/<!--[^>]*-->/g, '')
}

const options = (html: string) => [...html.matchAll(/<option value="(\d+)"([^>]*)>([^<]*)</g)].map(([, value, more, text]) => [Number(value), more.includes('selected'), text])

test('any photo of the album can be chosen by its place, and the one on display is selected', async () => {
  const rail = { photos: [1, 2, 3, 4, 5, 6, 7].map(name), place: 9, of: 20 }
  const found = options(await drawn([frame(rail), fetcher]))
  assert.equal(found.length, 20)
  assert.deepEqual(found.filter(([, selected]) => selected), [[9, true, '9 of 20']])
  // A choice stands until the frame reports it. One without an answer says so.
  assert.deepEqual(options(await drawn([frame(rail), fetcher], { goal: 17 })).filter(([, selected]) => selected), [[17, true, '17 of 20']])
  assert.match(await drawn([frame(rail), fetcher], { missed: true }), /No answer from the frame\. Try again\./)
})

test('without other photos there is nothing to choose', async () => {
  for (const rail of [undefined, { photos: [name(3)], place: 1, of: 1 }]) assert.deepEqual(options(await drawn([frame(rail), fetcher])), [])
})

test('the last fetch says what it used, but never beside the time of another fetch', async () => {
  assert.match(await drawn([frame(), fetcher]), /Last fetch: “Beach Days” · 20 photos/)
  for (const fetched of [{ at: '2031-01-06T16:30:00Z', text: '“Older” · 5 photos' }, { at: LAST, text: '' }]) {
    assert.doesNotMatch(await drawn([frame(), fetcher], { model: { ...MODEL, fetched } }), /Last fetch:|Older/)
  }
})

const button = (html: string, name: string) => [...html.matchAll(/<button[^>]*>[^]*?<\/button>/g)].map(([tag]) => tag).find(tag => tag.includes(name)) ?? ''

test('until a new session has answered the draft stays in its place and nothing can be sent', async () => {
  const filters = [{ name: 'Beach Days', selection: 'all_photos' }, { name: 'Half a na', selection: 'all_photos' }]
  for (const [state, keys] of [
    [{ draft: { ...MODEL.config, filters }, page: 'edit', index: 1 }, ['Save changes']], [{ seconds: 31, resume: 600 }, ['>Set<', 'Refresh now', '>Fetch<']],
  ] as const) {
    const [free, waits] = [await drawn([frame({ photos: [1, 2, 3].map(name), place: 2, of: 3 }), fetcher], state), await drawn([frame({ photos: [1, 2, 3].map(name), place: 2, of: 3 }), fetcher], state, false)]
    for (const key of keys) {
      assert.doesNotMatch(button(free, key) || 'disabled', / disabled/, key)
      assert.match(button(waits, key), / disabled/, key)
    }
    assert.match(waits, /<select id="photo-place"[^>]* disabled/)
    assert.match(waits, /data-unsaved=""/)
    // The line for a read that takes long is a stand-in here, and the only thing that is new.
    assert.equal(waits.replace('[FirstRead]', '').replaceAll(' disabled=""', ''), free.replaceAll(' disabled=""', ''))
  }
})

test('settings count as saved when the gateway reports them in its own words', () => {
  const draft: Config = { ...MODEL.config, filters: [{ paused: false, selection: 'album', name: 'Trips', album_name: 'Lakes', search_query: 'typed before', people: [], randomize: true }] }
  const saved: Config = { ...MODEL.config, filters: [{ name: 'Trips', selection: 'album', album_name: 'Lakes' }] }
  assert.ok(same(draft, saved))
  for (const part of [{ paused: true }, { randomize: false }, { rating: 4 }, { album_name: 'Hills' }, { people: ['Ada'] }]) {
    assert.ok(!same({ ...saved, filters: [{ ...saved.filters[0], ...part }] }, saved), JSON.stringify(part))
  }
  assert.ok(!same({ ...saved, num_photos: 21 }, saved))
  assert.ok(!same({ ...saved, filters: [...saved.filters, { name: 'More', selection: 'all_photos' }] }, saved))
  const [one, two] = ['a', 'b'].map(of => ({ [of]: { city: 'Town' } }))
  assert.ok(same({ ...saved, location_aliases: { ...one, ...two } }, { ...saved, location_aliases: { ...two, ...one } }))
})
