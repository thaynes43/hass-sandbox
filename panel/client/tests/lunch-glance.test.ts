import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import postcss from 'postcss'
import { lunchGlance, type SchoolDay, type SchoolEntry } from '../src/core/school-view.ts'
import { readView, type LunchSchool } from '../src/core/view-model.ts'
import { hasThemeRole } from './theme-source.ts'

// Synthetic rows only. No school, menu or date here is a real one.
function row(date: string, title: string, text = 'Text', status: SchoolDay['status'] = 'normal'): SchoolDay {
  return { date, title, text, status }
}

function lunch(state: string | null, schoolDays?: readonly SchoolDay[], key = 'menu'): SchoolEntry {
  return { key, label: 'Lunch', group: 'lunch', kind: 'sensor', state, attributes: {}, ...(schoolDays ? { schoolDays } : {}) }
}

const LONG = `${'Made-up dish with a made-up side, '.repeat(14)}and the last line`
const WEEK = [
  row('2031-12-15', 'North School', 'Pizza'),
  row('2031-12-16', 'North School', LONG),
  row('2031-12-16', 'South School', 'Soup\nBread'),
  row('2031-12-17', 'North School', 'Pasta'),
]
// What the gateway sends for the card: bounded to 200 characters, so the long menu is cut.
const SUMMARY = `2031-12-16 · North School — ${LONG}`.slice(0, 199) + '…'

test('the card reads the whole menu of every selected school for the published date and no other date', () => {
  const glance = lunchGlance([lunch(SUMMARY, WEEK)])
  assert.ok(glance)
  assert.equal(glance.date, '2031-12-16')
  assert.equal(glance.heading, 'Tuesday, December 16')
  assert.equal(glance.stale, false)
  assert.deepEqual(glance.rows, [WEEK[1], WEEK[2]])
  // The summary lost the end of the menu. The rows keep it to the last line.
  assert.ok(!SUMMARY.includes('and the last line'))
  assert.ok(glance.rows[0].text.endsWith('and the last line'))
  assert.ok(!JSON.stringify(glance).includes('Pizza') && !JSON.stringify(glance).includes('Pasta'))
})

test('without a published calendar only the summary can choose a date', () => {
  assert.equal(lunchGlance.length, 1, 'takes the entries and nothing to tell the time by')
  // A date far from any clock is still the one shown, exactly.
  assert.equal(lunchGlance([lunch('1999-01-04 · North School — Stew', [row('1999-01-04', 'North School', 'Stew')])])?.heading, 'Monday, January 4')
  // The summary names a date with no row: the neighbouring days are not used.
  assert.equal(lunchGlance([lunch('2031-12-18 · North School — Rice', WEEK)]), null)
  for (const state of [
    null, '', 'unavailable', 'North School — Pizza', '2031-12-16', '2031-12-16 North', ' 2031-12-16 · North',
    'Partial · 2031-12-16 · North', 'Stale ·2031-12-16 · North', '2031-02-30 · North', '31-12-16 · North',
  ]) {
    assert.equal(lunchGlance([lunch(state, WEEK)]), null, String(state))
  }
  assert.equal(lunchGlance([lunch(SUMMARY)]), null)
  assert.equal(lunchGlance([lunch(SUMMARY, [])]), null)
  assert.equal(lunchGlance([]), null)
})

// After the cutoff both seven-day rows can be in the past, even though
// the full menus include the first day back after a break.
const TARGET = '2031-12-23'
const RETURN = '2032-01-05'
const north: LunchSchool = {
  title: 'North', status: 'normal',
  days: [
    { date: '2031-12-22', options: ['Old pasta'] },
    { date: RETURN, options: ['Soup', 'Salad'], includes: ['Bread', 'Milk'] },
    { date: '2032-01-06', options: ['Later pasta'] },
  ],
}
const south: LunchSchool = {
  title: 'South', status: 'normal', days: [{ date: RETURN, options: ['Stew'] }],
}

function published(schools: LunchSchool[], state: string | null = null, target = TARGET) {
  const menu = lunch(state, [row('2031-12-22', 'North', 'Old pasta'), row('2031-12-22', 'South', 'Old stew')])
  return readView('home', { menu: { ...menu, lunchMenus: { target, schools } } }).entries
}

test('a break with a null summary shows both schools on the next listed day and preserves the browsing target', () => {
  const entries = published([north, south])
  const card = lunchGlance(entries)
  assert.ok(card)
  assert.deepEqual([card.date, card.heading, card.stale], [RETURN, 'Next · Monday, January 5', false])
  assert.deepEqual(card.rows, [
    row(RETURN, 'North', '1. Soup\n2. Salad\nIncludes: Bread & Milk'),
    row(RETURN, 'South', '1. Stew'),
  ])
  assert.equal(entries[0].lunchMenus?.target, TARGET)
  assert.deepEqual(entries[0].schoolDays?.map(day => day.date), ['2031-12-22', '2031-12-22'])
  // The same menu is now the target. Only the heading changes.
  const current = lunchGlance(published([north, south], RETURN + ' · North — Soup', RETURN))
  assert.equal(current?.heading, 'Monday, January 5')
  assert.deepEqual(current?.rows, card.rows)
})

test('a notice, an unreadable day or one published meal keeps every school on the cutoff date', () => {
  for (const [day, text] of [
    [{ notice: 'No school' }, 'No school'],
    [{ unreadable: true }, 'Menu could not be read'],
    [{ notice: 'Early release', options: ['Wrap'] }, 'Early release\n1. Wrap'],
  ] as const) {
    const card = lunchGlance(published([north, { ...south, days: [{ date: TARGET, ...day }, ...south.days] }]))
    assert.equal(card?.date, TARGET)
    assert.deepEqual(card?.rows.map(day => day.text), ['No menu listed', text])
  }
})

test('no future listing retains the selected schools and distinguishes missing reports and stale data', () => {
  const empty = { ...north, days: north.days.slice(0, 1) }
  const missing = { ...south, status: 'unavailable' as const, days: [] }
  const card = lunchGlance(published([empty, missing]))
  assert.equal(card?.date, TARGET)
  assert.deepEqual(card?.rows.map(day => [day.title, day.text]), [['North', 'No menu listed'], ['South', 'Menu unavailable']])
  assert.equal(lunchGlance(published([{ ...north, status: 'stale' }, south]))?.stale, true)
  assert.equal(lunchGlance(published([north, south], 'error'))?.stale, true)
  for (const state of ['unknown', 'unavailable', SUMMARY]) {
    assert.equal(lunchGlance(published([north, south], state)), null)
  }
})

test('stale shows from the summary or from a row, keeps the date, and clears with fresh data', () => {
  const old = WEEK.map((day) => ({ ...day, status: 'stale' as const }))
  const marked = lunchGlance([lunch(`Stale · ${SUMMARY}`, old)])
  assert.deepEqual([marked?.stale, marked?.date, marked?.rows.length], [true, '2031-12-16', 2])
  assert.equal(lunchGlance([lunch(`Stale · ${SUMMARY}`, WEEK)])?.stale, true)
  assert.equal(lunchGlance([lunch(SUMMARY, old)])?.stale, true)
  // Only the published date's rows count.
  assert.equal(lunchGlance([lunch(SUMMARY, [row('2031-12-15', 'North School', 'Pizza', 'stale'), WEEK[1]])])?.stale, false)
  // Nothing is remembered between readings.
  assert.equal(lunchGlance([lunch(SUMMARY, WEEK)])?.stale, false)
  // Stale with no week rows keeps the summary, which still says so.
  assert.equal(lunchGlance([lunch(`Stale · ${SUMMARY}`)]), null)
})

test('a new date or selection starts a new reading, and a refresh of the same menu does not', () => {
  const mark = (state: string, days: readonly SchoolDay[]) => lunchGlance([lunch(state, days)])?.mark
  const first = mark(SUMMARY, WEEK)
  assert.ok(first)
  assert.equal(mark(SUMMARY, WEEK.map((day) => ({ ...day, text: `${day.text} again` }))), first)
  assert.equal(mark(`Stale · ${SUMMARY}`, WEEK), first)
  assert.notEqual(mark('2031-12-17 · North School — Pasta', WEEK), first)
  assert.notEqual(mark(SUMMARY, WEEK.filter((day) => day.title !== 'South School')), first)
  // One selection's rows never appear under another.
  assert.deepEqual(lunchGlance([lunch(SUMMARY, WEEK.filter((day) => day.title !== 'South School'))])?.rows, [WEEK[1]])
})

test('several entries share one date or the card keeps its summaries', () => {
  const other = lunch('2031-12-16 · East School — Curry', [row('2031-12-16', 'East School', 'Curry')], 'other')
  assert.deepEqual(lunchGlance([lunch(SUMMARY, WEEK), other])?.rows.map((day) => day.title), ['North School', 'South School', 'East School'])
  assert.equal(lunchGlance([lunch(SUMMARY, WEEK), lunch('2031-12-17 · East School — Curry', [row('2031-12-17', 'East School')], 'other')]), null)
  assert.equal(lunchGlance([lunch(SUMMARY, WEEK), lunch('Made-up text', undefined, 'other')]), null)
})

test('the wire rows reach the glance through the view, and a refused week falls back', () => {
  const wire = { label: 'Lunch', group: 'lunch', kind: 'sensor', state: SUMMARY, attributes: {} }
  const { entries } = readView('home', { menu: { ...wire, schoolDays: WEEK } })
  assert.deepEqual(lunchGlance(entries)?.rows, [WEEK[1], WEEK[2]])
  assert.equal(lunchGlance(readView('home', { menu: { ...wire, schoolDays: [{ ...WEEK[1], status: 'ok' }] } }).entries), null)
})

const card = readFileSync(new URL('../src/views/GroupCard.svelte', import.meta.url), 'utf8')
const component = readFileSync(new URL('../src/views/LunchGlance.svelte', import.meta.url), 'utf8')
const markup = component.slice(component.indexOf('</script>'), component.indexOf('<style>'))

test('both school sections stay on Home and preserve the published date and complete text', () => {
  assert.match(card, /const lunch = \$derived\(group === 'lunch' \? lunchGlance\(entries\) : null\)/)
  assert.match(card, /\{:else if lunch\}\s*<LunchGlance card=\{lunch\} \/>/)
  assert.match(markup, /\{#key card\.mark\}/)
  assert.match(markup, /\{#each card\.rows as row, at \(at\)\}/)
  assert.match(markup, /data-testid="lunch-school-section"/)
  assert.match(markup, /data-testid="lunch-menu-scroll"/)
  assert.match(card, /else open\(event\.target, face\)/)
  assert.match(card, /target\.closest\('\[data-meal-overflow\]'\)/)
  for (const text of ['{card.heading}', '{row.title}', '{row.menuLines ?? row.text}', 'data-testid="lunch-stale"']) assert.ok(markup.includes(text), text)
  assert.doesNotMatch(component, /@html|innerHTML|fetch\(|XMLHttpRequest|WebSocket|localStorage|slice\(|substring\(/)
})

test('each long menu scrolls independently in whole lines, using theme roles and no clipping of text', () => {
  const sheet = postcss.parse(component.slice(component.indexOf('<style>') + 7, component.indexOf('</style>')))
  const rules = new Map<string, Record<string, string>>()
  sheet.walkRules((rule) => {
    const found = rules.get(rule.selector) ?? {}
    rule.walkDecls((declaration) => {
      found[declaration.prop] = declaration.value
      assert.doesNotMatch(declaration.value, /#|rgb|hsl|light-dark|\b(?:white|black|red|green|blue|gray|grey)\b/i, declaration.prop)
      for (const [, token] of declaration.value.matchAll(/var\((--[\w-]+)\)/g)) {
        assert.ok(['--meal-line', '--badge'].includes(token) || hasThemeRole(token), token)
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
  assert.deepEqual([menu?.['white-space'], menu?.height, menu?.['-webkit-line-clamp']], ['pre-line', undefined, undefined])
  assert.equal(rules.get('.meal-school')?.['grid-template-rows'], 'auto minmax(0, 1fr)')
  assert.deepEqual([rules.get('.meal-stale')?.background, rules.get('.meal-stale')?.color], ['var(--error)', 'var(--on-error)'])
  assert.equal(scroll?.['--snap-step'], 'menu')
  assert.ok(scroll?.height.includes('round(down, 100cqh, var(--meal-line))'))
  const runtime = readFileSync(new URL('../src/shell/runtime.ts', import.meta.url), 'utf8')
  assert.ok(runtime.includes("step === 'menu' ? parseFloat(style.lineHeight)"))
  assert.match(component, /observer\.disconnect\(\)/)
})
