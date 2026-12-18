import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import postcss from 'postcss'
import { lunchGlance, type SchoolDay, type SchoolEntry } from '../src/core/school-view.ts'
import { readView } from '../src/core/view-model.ts'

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

test('the date comes from the summary alone: no clock, no cutoff and no nearest day', () => {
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
const markup = card.slice(card.indexOf('</script>'))

test('the Lunch card scrolls its own rows under a heading that still opens the detail', () => {
  const scroll = /<span class="lunch-scroll"[^>]*>/.exec(markup)
  assert.ok(scroll)
  for (const part of ['bind:this={scroller}', 'data-testid="lunch-scroll"', 'data-overflow={overflow || undefined}']) {
    assert.ok(scroll[0].includes(part), part)
  }
  // The bottom fade must clear when the last line is in view.
  assert.ok(scroll[0].includes('onscroll={measure}'))
  assert.ok(scroll[0].includes('data-end={atEnd || undefined}'))
  // The heading is before the rows and outside them, so a tap on it is never taken for a scroll.
  assert.ok(markup.indexOf('<span class="head">') < scroll.index)
  assert.ok(markup.indexOf('</span>', markup.indexOf('<span class="head">')) < scroll.index)
  // Only this group, only with rows for the published date, and re-made when the date or selection changes.
  assert.match(card, /const lunch = \$derived\(group === 'lunch' \? lunchGlance\(entries\) : null\)/)
  assert.match(markup, /\{:else if lunch\}\s*(?:<!--[^>]*-->\s*)?\{#key lunch\.mark\}/)
  assert.match(card, /void \[agenda, lunch, place, mode\]/)
  // A touch on rows that scroll is for scrolling. Rows that fit, the heading and the keyboard still open the detail.
  assert.match(card, /else open\(event\.target, face\)/)
  assert.match(card, /if \(overflow && scroller\?\.contains\(target\)\) return\n\s*else if \(entries\.length > 0\) detail\.set\(\{ title: label, group \}\)/)
  // Text only, from the entries the card already holds.
  for (const text of ['{lunch.heading}', '{row.title}', '{row.text}', 'data-testid="lunch-stale"']) assert.ok(markup.includes(text), text)
  assert.doesNotMatch(card, /@html|innerHTML|fetch\(|XMLHttpRequest|WebSocket|localStorage/)
})

test('the lunch rows scroll by touch inside the fixed card, in role colours every palette defines', () => {
  const sheet = postcss.parse(readFileSync(new URL('../src/styles/app.css', import.meta.url), 'utf8'))
  const palettes: string[][] = []
  const shared = new Set<string>()
  const rules = new Map<string, Record<string, string>>()
  sheet.walkRules((rule) => {
    const tokens = rule.nodes.flatMap((node) => (node.type === 'decl' && node.prop.startsWith('--') ? [node.prop] : []))
    if (/\[data-palette=/.test(rule.selector)) palettes.push(tokens)
    else if (rule.selector === ':root') tokens.forEach((token) => shared.add(token))
    if (!/\.lunch-/.test(rule.selector)) return
    // Lunch rules stand alone: no other card's selector shares them.
    assert.ok(rule.selectors.every((selector) => selector.startsWith('.lunch-')), rule.selector)
    const found = rules.get(rule.selector) ?? {}
    rule.walkDecls((declaration) => {
      found[declaration.prop] = declaration.value
      assert.doesNotMatch(declaration.value, /#|rgb|hsl|light-dark|\b(?:white|black|red|green|blue|gray|grey)\b/i, declaration.prop)
      for (const [, token] of declaration.value.matchAll(/var\((--[\w-]+)\)/g)) {
        assert.ok(shared.has(token) || palettes.every((palette) => palette.includes(token)), token)
      }
    })
    rules.set(rule.selector, found)
  })
  assert.equal(palettes.length, 4)
  const scroll = rules.get('.lunch-scroll')
  assert.deepEqual(
    [scroll?.['overflow-y'], scroll?.['min-height'], scroll?.['touch-action'], scroll?.['overscroll-behavior'], scroll?.flex],
    ['auto', '0', 'pan-y', 'contain', '1 1 auto'],
  )
  // The menu wraps at its natural length: no line clamp and no fixed height.
  const menu = rules.get('.lunch-menu')
  assert.deepEqual([menu?.flex, menu?.['white-space'], menu?.height, menu?.['-webkit-line-clamp']], ['none', 'pre-line', undefined, undefined])
  assert.equal(rules.get('.lunch-day')?.position, 'sticky')
  assert.deepEqual([rules.get('.lunch-stale')?.background, rules.get('.lunch-stale')?.color], ['var(--error)', 'var(--on-error)'])
})
