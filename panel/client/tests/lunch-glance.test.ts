import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import postcss from 'postcss'
import { describe, readView } from '../src/core/view-model.ts'
import { hasThemeRole } from './theme-source.ts'

// Synthetic rows only. No school, menu or date here is a real one. The gateway chooses the date and writes
// every word of the card; gateway/tests/test_school_card.py covers those.
const ROW = { when: '', title: 'North School', text: '1. Soup\n2. Salad\nIncludes: Bread & Milk', day: null, icons: [] }
const CARD = { today: '2031-12-16', when: 'Today · ', title: 'Tuesday, December 16', flag: '', note: '', rows: [ROW, { ...ROW, title: 'South School', text: 'Stew' }] }
const SUMMARY = '2031-12-16 · North School — Soup'

function read(schoolCard: unknown, changes: Record<string, unknown> = {}) {
  return readView('home', { menu: { label: 'Lunch', group: 'lunch', kind: 'sensor', state: SUMMARY, attributes: {}, schoolCard, ...changes } }).entries[0]
}

test('a card reaches Home whole, on a Lunch or Schedule sensor only', () => {
  assert.deepEqual(read(CARD).schoolCard, CARD)
  assert.deepEqual(read(CARD, { state: null }).schoolCard, CARD, 'a day off has no reading of its own')
  assert.deepEqual(read(CARD, { group: 'schedule' }).schoolCard, CARD)
  // A long menu is never cut on the way.
  const long = 'Made-up dish with a made-up side, '.repeat(200)
  assert.equal(read({ ...CARD, rows: [{ ...ROW, text: long }] }).schoolCard?.rows[0].text, long)
  for (const changes of [{ group: 'weather' }, { kind: 'input_text' }]) assert.equal(read(CARD, changes).schoolCard, undefined)
})

test('a malformed card is dropped whole and the summary shows', () => {
  for (const [name, card] of Object.entries({
    missing: undefined, null: null, text: 'Soup', list: [CARD], 'no rows': { ...CARD, rows: undefined }, 'rows as an object': { ...CARD, rows: { 0: ROW } },
    'a number for the day word': { ...CARD, when: 3 }, 'no title': { ...CARD, title: undefined }, 'no flag': { ...CARD, flag: null }, 'no note': { ...CARD, note: undefined },
    'no date': { ...CARD, today: undefined }, 'row null': { ...CARD, rows: [null] }, 'row without text': { ...CARD, rows: [{ ...ROW, text: undefined }] },
    'second row bad': { ...CARD, rows: [ROW, { ...ROW, title: 7 }] }, 'day zero': { ...CARD, rows: [{ ...ROW, day: 0 }] }, 'day seven': { ...CARD, rows: [{ ...ROW, day: 7 }] },
    'day as text': { ...CARD, rows: [{ ...ROW, day: '3' }] }, 'icons as text': { ...CARD, rows: [{ ...ROW, icons: 'flask' }] }, 'icon not text': { ...CARD, rows: [{ ...ROW, icons: ['flask', 7] }] },
    'icon too long': { ...CARD, rows: [{ ...ROW, icons: ['a'.repeat(25)] }] },
  })) {
    const entry = read(card)
    assert.equal(entry.schoolCard, undefined, name)
    assert.deepEqual([describe(entry, 0).value, describe(entry, 0).note], [SUMMARY, true], name)
  }
})

const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const component = readFileSync(new URL('../src/views/LunchGlance.svelte', import.meta.url), 'utf8')
const markup = component.slice(component.indexOf('</script>'), component.indexOf('<style>'))

test('both school sections stay on Home and preserve the published date and complete text', () => {
  assert.ok(card.includes("group === 'lunch' && (school?.when || school?.rows.length) ? school : null"))
  // A display that lost its connection overnight cannot call yesterday's menu today's.
  assert.ok(card.includes('$derived(school?.today === civilToday($now))'))
  assert.ok(card.includes("{fresh ? lunch.when : ''}{lunch.title}"))
  assert.match(card, /\{:else if lunch\}\s*<LunchGlance card=\{lunch\} \/>/)
  assert.match(markup, /\{#key card\.title\}/)
  assert.match(markup, /\{#each card\.rows as row, at \(at\)\}/)
  assert.match(markup, /data-testid="lunch-school-section"/)
  assert.match(markup, /data-testid="lunch-menu-scroll"/)
  assert.match(card, /else open\(event\.target, face\)/)
  assert.match(card, /target\.closest\('\[data-meal-overflow\]'\)/)
  for (const text of ['{row.title}', "row.text.split('\\n')", '{number}']) assert.ok(markup.includes(text), text)
  // A break falls between dishes as well as inside them, and a day off with no menus has its one line.
  for (const text of ["{text + ' '}", '{card.note}']) assert.ok(markup.includes(text), text)
  for (const text of ['data-testid="lunch-date"', 'data-testid="lunch-stale"']) assert.ok(card.includes(text), text)
  assert.doesNotMatch(component, /@html|innerHTML|fetch\(|XMLHttpRequest|WebSocket|localStorage|slice\(|substring\(/)
})

test('the menus take the largest type that fits, and only one too long for the smallest scrolls, in whole lines', () => {
  const sheet = postcss.parse(component.slice(component.indexOf('<style>') + 7, component.indexOf('</style>')))
  const rules = new Map<string, Record<string, string>>()
  sheet.walkRules((rule) => {
    const found = rules.get(rule.selector) ?? {}
    rule.walkDecls((declaration) => {
      found[declaration.prop] = declaration.value
      assert.doesNotMatch(declaration.value, /#|rgb|hsl|light-dark|\b(?:white|black|red|green|blue|gray|grey)\b/i, declaration.prop)
      for (const [, token] of declaration.value.matchAll(/var\((--[\w-]+)\)/g)) {
        assert.ok(['--meal-line', '--step'].includes(token) || hasThemeRole(token), token)
      }
    })
    rules.set(rule.selector, found)
  })
  const scroll = rules.get('.meal-scroll')
  assert.deepEqual(
    [scroll?.['overflow-y'], scroll?.['touch-action'], scroll?.['overscroll-behavior']],
    ['auto', 'pan-y', 'contain'],
  )
  const menu = rules.get('.meal-board .meal-school .lunch-menu')
  assert.deepEqual([menu?.height, menu?.['max-height'], menu?.['-webkit-line-clamp']], [undefined, undefined, undefined])
  assert.equal(rules.get('.meal-school')?.['grid-template-rows'], 'minmax(0, 1fr)')
  // The school's name opens its own menu, so a run spends no line on it.
  assert.match(markup, /<span class="lunch-menu">\s*<span class="lunch-school">\{row\.title\}<\/span>/)
  assert.equal(rules.get('.meal-board:global([data-run]) .lunch-menu')?.display, 'block')
  // Rows share the height by need, so a short menu leaves its lines to a longer one on every display.
  assert.equal(rules.get('.meal-board')?.['grid-auto-rows'], 'auto')
  assert.equal(component.includes('@media'), false)
  // 13 to 18 px at 1080 lines. At 720 the smallest is 9 px, no smaller on the same glass than 13 px at 1080.
  const size = /^calc\((\d+)px \+ ([\d.]+)vh - var\(--step, 0\) \* 1px\)$/.exec(rules.get('.meal-board')?.['font-size'] ?? '')
  assert.ok(size)
  for (const [height, large] of [[1080, 18], [720, 14]]) {
    const top = Number(size[1]) + Number(size[2]) * height / 100
    assert.ok(Math.abs(top - large) < 0.1 && (top - 5) / height > 12.9 / 1080 - 0.0001, String(height))
  }
  // A line for each dish first, at the four larger sizes, then one run of dishes at all six.
  const steps = Array.from({ length: 10 }, (_, attempt) => [attempt > 3, attempt % 4 + (attempt > 7 ? 4 : 0)])
  assert.deepEqual(steps.map(([run, step]) => `${run ? 'run' : 'list'} ${step}`),
    ['list 0', 'list 1', 'list 2', 'list 3', 'run 0', 'run 1', 'run 2', 'run 3', 'run 4', 'run 5'])
  assert.ok(component.includes("root.toggleAttribute('data-run', attempt > 3)") && component.includes('String(attempt % 4 + (attempt > 7 ? 4 : 0))'))
  assert.equal(scroll?.['--snap-step'], 'menu')
  assert.equal(scroll?.['max-height'], 'round(down, 100%, var(--meal-line))')
  // Whole pixels: with a fraction the end of a scrolled menu cuts its first line.
  for (const selector of ['.meal-board', '.meal-board:global([data-run])']) {
    assert.match(rules.get(selector)?.['--meal-line'] ?? '', /^round\(1\.\d+em, 1px\)$/, selector)
  }
  // Beside the warning a long day wraps. It must not take the width of the card's name.
  const glance = readFileSync(new URL('../src/styles/glance.css', import.meta.url), 'utf8')
  assert.match(glance, /\.head:has\(> \.meal-date\) > \.title \{ flex: 1 0 auto; \}/)
  assert.doesNotMatch(/\.meal-date \{[^}]*\}/.exec(glance)![0], /nowrap/)
  const runtime = readFileSync(new URL('../src/shell/runtime.ts', import.meta.url), 'utf8')
  assert.ok(runtime.includes("step === 'menu' ? parseFloat(style.lineHeight)"))
  assert.match(component, /observer\.disconnect\(\)/)
})
