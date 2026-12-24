import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import type { Config, Filter, Form } from '../src/core/photo-settings.ts'

// The gateway's own tests hold its form against what it accepts. Here the form and every name are made up.

type View = Component<Record<string, unknown>>
/** The server render of a view, as a module that a page of another view can import. */
const view = (name: string, inside: Record<string, string> = {}) => 'data:text/javascript,' + encodeURIComponent(
  compile(readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8'), { filename: `${name}.svelte`, generate: 'server' }).js.code
    .replaceAll(/from '(svelte[^']*)'/g, (_, module: string) => `from '${import.meta.resolve(module)}'`)
    .replaceAll(/from '\.\/(\w+)\.svelte'/g, (_, module: string) => `from '${inside[module]}'`)).replaceAll("'", '%27')
const field = view('FormField')
const { default: FormField } = await import(field) as { default: View }
const { default: PhotoForm } = await import(view('PhotoForm', { FormField: field })) as { default: View }
const plain = (html: string) => html.replaceAll(/<!--[^>]*-->/g, '')

const FORM = {
  all_photos: [
    { key: 'name', label: 'Called', required: true },
    { key: 'people', label: 'Who' },
    { key: 'randomize', label: 'Mixed', kind: 'checkbox', none: true, off: true },
  ],
  search: [
    { key: 'selection', label: 'Out of', choices: [['all_photos', 'All of them'], ['search', 'Some']] },
    { key: 'search_pool_size', label: 'How many', kind: 'number', min: 2, max: 70, none: 25, with: 'randomize', hint: 'As many as this.' },
    { key: 'taken_after', label: 'Since', kind: 'date', timed: 'A saved time.' },
    { key: 'recurring_date_ranges', label: 'Days' },
  ],
  album: [{ key: 'album_name', label: 'Album', wide: true, required: true, from: 'albums', example: 'Any album' }],
  preferences: [{ key: 'num_photos', label: 'At once', kind: 'number', max: 30, required: true }],
  places: [{ key: 'city', label: 'Town', length: 9 }],
  most: { aliases: 2, people: 2 },
  words: { anyday: 'Any day.', used: 'In use.', needed: 'One is needed.', full: 'No more places.', both: 'Two are needed.' },
} as unknown as Form

const CONFIG: Config = {
  filters: [], num_photos: 12, update_interval_minutes: 60, people_cutoff: 1, show_favorite_people_only: false,
  favorite_people: ['Ada'], location_aliases: { Cabin: { city: 'Harbor' } }, download_quality: 'original',
}

const draw = (filter?: Partial<Filter>, config: Partial<Config> = {}) => plain(render(PhotoForm, { props: {
  form: FORM, config: { ...CONFIG, ...config }, filter: filter && { name: 'Trips', ...filter },
  people: ['Ada', 'Bea', 'Cy'], albums: ['Lake'], change() {}, partial() {}, left() {},
} }).body)
/** The input below this label. */
const input = (body: string, label: string) => new RegExp(`<span>${label}</span>\\s*(<(?:input|select)[^>]*>)`).exec(body)?.[1] ?? ''

test('a source shows the fields that the gateway names for it, in that order', () => {
  const labels = (body: string) => [...body.matchAll(/<(?:span|label)[^>]*>(Called|Who|Mixed|Out of|How many|Since|Days|Album|At once)</g)].map(([, label]) => label)
  assert.deepEqual(labels(draw({ selection: 'all_photos' })), ['Called', 'Who', 'Mixed'])
  assert.deepEqual(labels(draw({ selection: 'search' })), ['Out of', 'How many', 'Since', 'Days'])
  assert.deepEqual(labels(draw({ selection: 'album' })), ['Album'])
  assert.deepEqual(labels(draw()), ['At once'])
  assert.match(draw({ selection: 'search' }), /<option value="all_photos"[^>]*>All of them<\/option><option value="search"[^>]*>Some<\/option>/)
})

test('Save asks the inputs, so they carry the limits', () => {
  const pool = input(draw({ selection: 'search' }), 'How many')
  for (const part of ['type="number"', 'min="2"', 'max="70"', 'value="25"']) assert.ok(pool.includes(part), `${part} in ${pool}`)
  assert.ok(!pool.includes('required'), 'an emptied number falls back to what counts without it')
  assert.match(input(draw(), 'At once'), /max="30"/)
  assert.match(input(draw(), 'At once'), /required/)
  assert.match(input(draw({ selection: 'album' }), 'Album'), /placeholder="Any album"/)
  assert.match(input(draw({ selection: 'album' }), 'Album'), /required/)
  assert.match(input(draw(), 'Town'), /maxlength="9"/)
  assert.match(draw({ selection: 'search', recurring_date_ranges: [{ start: '12-20' }] }), /pattern="\[0-9\]\{2\}-\[0-9\]\{2\}"/)
})

test('a field that counts only with another is not asked without it', () => {
  assert.doesNotMatch(draw({ selection: 'search', randomize: false }), /How many/)
  assert.match(draw({ selection: 'search', search_pool_size: 40 }), /value="40"/)
  assert.match(draw({ selection: 'all_photos' }), /<input type="checkbox" checked="" disabled=""\/?>\s*<span>Mixed/)
})

test('a saved time is text, or a date input would lose it', () => {
  assert.match(input(draw({ selection: 'search', taken_after: '2030-05-06' }), 'Since'), /type="date"/)
  const timed = draw({ selection: 'search', taken_after: '2030-05-06T07:08:09-05:00' })
  assert.match(input(timed, 'Since'), /type="text" value="2030-05-06T07:08:09-05:00"/)
  assert.match(timed, /A saved time\./)
})

test('people and places end at their number, and a place in use stays', () => {
  assert.match(draw({ selection: 'all_photos', people: ['Bea'] }), /\+ Ada<\/button>/)
  assert.doesNotMatch(draw({ selection: 'all_photos', people: ['Bea'] }), /\+ Cy/, 'one suggestion, as the settings say')
  assert.match(draw({ selection: 'all_photos' }, { show_favorite_people_only: true, favorite_people: ['Cy'] }), /\+ Cy<\/button>/)
  assert.doesNotMatch(draw(), /<select[^>]*disabled/)
  assert.match(draw(undefined, { favorite_people: ['Ada', 'Gone'] }), /<select[^>]*disabled/)
  assert.match(draw(undefined, { favorite_people: ['Ada', 'Gone'] }), /Gone · unavailable/)
  assert.match(draw(), /Two are needed\./)
  assert.match(draw(undefined, { location_aliases: { Cabin: {}, Lake: {} } }), /No more places\./)
  assert.match(draw(), /One is needed\./)
  assert.match(draw(undefined, { filters: [{ name: 'Trips', selection: 'all_photos', location: 'Cabin' }] }), /In use\..*disabled/s)
})

test('one field serves every form', () => {
  const one = (part: Record<string, unknown>, rest: Record<string, unknown> = {}) =>
    plain(render(FormField, { props: { field: { key: 'any', label: 'Name', ...part }, value: 'Harbor', change() {}, ...rest } }).body)
  assert.match(one({}), /<input type="text" value="Harbor"[^>]*>/)
  for (const kind of ['time', 'datetime-local', 'color', 'range']) assert.ok(one({ kind }).includes(`type="${kind}"`), kind)
  assert.match(one({ rows: 3, length: 40, example: 'Anything' }), /<textarea rows="3" maxlength="40" placeholder="Anything">Harbor<\/textarea>/)
  assert.match(one({}, { from: ['Lake', 'Cabin'] }), /<input[^>]* list="([^"]+)"[^>]*>\s*<datalist id="\1"><option value="Lake"[^>]*><\/option><option value="Cabin"/)
  // The form can close all of its fields while something is on its way.
  for (const part of [{}, { rows: 2 }, { kind: 'checkbox' }, { choices: [['a', 'A']] }]) {
    assert.doesNotMatch(one(part), /disabled/)
    assert.match(one(part, { disabled: true }), /<(?:input|textarea|select)[^>]* disabled/)
    assert.match(one({ ...part, off: true }), /<(?:input|textarea|select)[^>]* disabled/)
  }
})
