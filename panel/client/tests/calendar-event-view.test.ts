import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import test from 'node:test'
import { fileURLToPath } from 'node:url'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { readView, type Entry } from '../src/core/view-model.ts'

// The agenda as rendered markup, with the day chosen or the event opened set in advance. Taps, focus and
// scrolling need a browser and are not covered here. Every event is made up.
const PICKED = 'let picked: string | null = $state.raw(null)'
const OPENED = 'let opened: { key: string; row: string; top: number } | null = $state.raw(null)'

registerHooks({
  load(url, context, next) {
    const { pathname, searchParams } = new URL(url)
    // No browser runtime on the server. The viewer must never ask for a grant or issue a request.
    if (pathname.endsWith('/core/card-actions.ts')) {
      return { format: 'module', shortCircuit: true, source:
        "export function cardEpoch() { throw new Error('Viewer asked for an epoch') } export const cardRequest = cardEpoch" }
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    let source = readFileSync(fileURLToPath(url.replace(/\?.*$/, '')), 'utf8')
    source = source.replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'0'")
    for (const [name, line] of [['picked', PICKED], ['opened', OPENED]]) {
      const seed = searchParams.get(name)
      if (seed === null) continue
      assert.ok(source.includes(line), name)
      source = source.replace(line, line.replace('(null)', `(${seed})`))
    }
    return { format: 'module', shortCircuit: true, source: compile(source, { filename: pathname, generate: 'server' }).js.code }
  },
})

const NOW = Date.parse('2026-12-14T15:00:00Z')
const event = (message: string, start_time: string, end_time: string, extra: object = {}, state = 'off') =>
  ({ label: 'Test calendar', group: 'calendar', kind: 'calendar', state, attributes: { message, start_time, end_time, ...extra } })

function entries(model: Record<string, ReturnType<typeof event>>): readonly Entry[] {
  return readView('home', model).byGroup.calendar ?? []
}

const WEEK = entries({
  one: event('Practice', '2026-12-15T17:30:00-05:00', '2026-12-15T19:00:00-05:00', { recurring: true }),
  two: event('Trip', '2026-12-16', '2026-12-18'),
  gone: { ...event('Hidden', '', ''), state: 'unavailable' },
  more: event('4 more this week', '', ''),
})

async function draw(list: readonly Entry[], seed: { picked?: string; opened?: string } = {}, now = NOW): Promise<string> {
  const query = new URLSearchParams()
  if (seed.picked) query.set('picked', JSON.stringify(seed.picked))
  if (seed.opened) query.set('opened', JSON.stringify({ key: seed.opened, row: `detail-${seed.opened}`, top: 0 }))
  const module = await import(`../src/views/CalendarAgenda.svelte?${query}`) as { default: Component<{ entries: readonly Entry[]; now: number }> }
  return render(module.default, { props: { entries: list, now } }).body
}

const days = (html: string) => [...html.matchAll(/data-testid="agenda-day-([^"]+)"/g)].map(([, day]) => day)
const tag = (html: string, id: string) => new RegExp(`<(?:button|div)[^>]*data-testid="${id}"[^>]*>`).exec(html)?.[0] ?? ''
const off = (html: string, id: string) => /\sdisabled(?:=|\s|>)/.test(tag(html, id))

test('the week lists seven days, and each event is a button while other readings are not', async () => {
  const html = await draw(WEEK)
  assert.equal(days(html).length, 7)
  assert.doesNotMatch(html, /agenda-month/)
  assert.equal([...html.matchAll(/data-testid="agenda-pick-/g)].length, 7)
  for (const id of ['detail-one', 'detail-two', 'agenda-repeat-two']) assert.match(tag(html, id), /^<button/, id)
  for (const id of ['detail-gone', 'detail-more']) assert.match(tag(html, id), /^<div/, id)
  assert.equal(html.match(/Repeats/g)?.length, 1)
  assert.deepEqual([off(html, 'agenda-prev'), off(html, 'agenda-next')], [true, false])
})

test('one chosen day shows alone, stops at both edges and keeps the unavailable notice', async () => {
  for (const [picked, edges] of [['2026-12-14', [true, false]], ['2026-12-17', [false, false]], ['2026-12-20', [false, true]]] as const) {
    const html = await draw(WEEK, { picked })
    assert.deepEqual(days(html), [picked])
    assert.deepEqual([off(html, 'agenda-prev'), off(html, 'agenda-next')], edges, picked)
    assert.match(tag(html, `agenda-pick-${picked}`), /aria-pressed="true"/)
    assert.match(tag(html, 'agenda-week'), /aria-pressed="false"/)
    assert.ok(html.includes('1 calendar is unavailable') && html.includes('4 more this week'), picked)
  }
})

test('a chosen day that has passed returns to the week', async () => {
  const html = await draw(WEEK, { picked: '2026-12-14' }, NOW + 86_400_000)
  assert.equal(days(html).length, 7)
  assert.match(tag(html, 'agenda-week'), /aria-pressed="true"/)
})

test('an open event replaces the agenda and offers Back', async () => {
  const html = await draw(WEEK, { opened: 'one' })
  assert.equal(days(html).length, 0)
  assert.match(tag(html, 'event-back'), /^<button/)
  for (const text of ['Practice', 'Upcoming', '5:30 PM', '7:00 PM', '1 h 30 min', 'Repeating event']) assert.ok(html.includes(text), text)
})

test('an open event that is removed or loses its calendar says so and shows nothing old', async () => {
  const lost = entries({ one: { ...event('Practice', '2026-12-15', '2026-12-16'), state: 'unavailable' } })
  for (const list of [[], lost]) {
    const html = await draw(list, { opened: 'one' })
    assert.ok(html.includes('This event is no longer reported.') && tag(html, 'event-back'))
    assert.ok(!html.includes('Practice'))
  }
})

test('event text is escaped', async () => {
  const html = await draw(entries({ one: event('<img src=x onerror=alert(1)>', '2026-12-15', '2026-12-16') }), { opened: 'one' })
  assert.ok(html.includes('&lt;img') && !html.includes('<img'))
})
