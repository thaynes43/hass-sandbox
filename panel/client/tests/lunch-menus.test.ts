import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import type { Component } from 'svelte'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { dayLabel, lunchChoice, lunchMonth, lunchOn, lunchWeek, weekday, type LunchAccess } from '../src/core/school-view.ts'
import { readView, type LunchMenus, type LunchSchool } from '../src/core/view-model.ts'

// Synthetic menus only. Wednesday 2031-10-29 10:00 in New York is 14:00 UTC.
const NOW = Date.UTC(2031, 9, 29, 14)
const MENUS: LunchMenus = {
  target: '2031-10-30',
  schools: [
    { title: 'North', status: 'normal', days: [
      { date: '2031-10-01', options: ['Early month'] },
      { date: '2031-10-27', notice: 'Early release', options: ['Pasta', 'Soup'], includes: ['Fruit', 'Milk'] },
      { date: '2031-10-29', unreadable: true },
      { date: '2031-10-30', options: ['Rice & beans'] },
      { date: '2031-11-03', options: ['Next month'] },
      { date: '2032-01-05', notice: 'No school' },
    ] },
    { title: 'South', status: 'stale', days: [{ date: '2031-10-30', options: ['Salad'] }] },
    { title: 'East', status: 'unavailable', days: [] },
  ],
}
const [NORTH, SOUTH, EAST] = MENUS.schools
const base = { label: 'School', group: 'lunch', kind: 'sensor', state: null, attributes: {} }

function parsed(lunchMenus: unknown, changes = {}) {
  return readView('home', { menu: { ...base, ...changes, lunchMenus } }).entries[0].lunchMenus
}

test('the week is Monday to Friday of the target week for every school, with blanks kept', () => {
  const week = lunchWeek(MENUS, NOW, 0)
  assert.deepEqual(week.dates.map(dayLabel), ['Mon Oct 27', 'Tue Oct 28', 'Wed Oct 29', 'Thu Oct 30', 'Fri Oct 31'])
  assert.equal(week.target, '2031-10-30')
  assert.deepEqual(week.schools.map((school) => [school.title, school.status, week.dates.map((date) => lunchOn(school, date)?.options?.[0] ?? null)]), [
    ['North', 'normal', ['Pasta', null, null, 'Rice & beans', null]],
    ['South', 'stale', [null, null, null, 'Salad', null]],
    ['East', 'unavailable', [null, null, null, null, null]],
  ])
  // A week that spans two months or years, and a clock that cannot be read.
  assert.deepEqual(lunchWeek({ schools: [], target: '2032-01-01' }, Number.NaN, 0).dates,
    ['2031-12-29', '2031-12-30', '2031-12-31', '2032-01-01', '2032-01-02'])
})

test('a week with no menu left opens on the week of the next one, as on Home', () => {
  const schools = [{ title: 'North', status: 'normal' as const, days: [{ date: '2031-10-27', options: ['Pasta'] }, { date: '2031-11-10', options: ['Soup'] }] }]
  const at = (now: string, target: string) => lunchWeek({ target, schools }, Date.parse(now), 0)
  const after = at('2031-10-29T12:00:00-04:00', '2031-10-29')
  assert.deepEqual([after.label, after.target, after.dates[0]], ['Week of Nov 10', '2031-11-10', '2031-11-10'])
  assert.deepEqual(lunchOn(after.schools[0], after.dates[0])?.options, ['Soup'])
  assert.deepEqual([at('2031-10-27T08:00:00-04:00', '2031-10-27')].map((week) => [week.label, week.target]), [['This Week', '2031-10-27']])
  // Friday after lunch: the target is Monday, so this week is no longer the one shown.
  assert.equal(at('2031-11-07T13:00:00-05:00', '2031-11-10').label, 'Week of Nov 10')
  // Nothing listed at all keeps the target's own week.
  assert.deepEqual([at('2031-11-12T12:00:00-05:00', '2031-11-12')].map((week) => [week.label, week.target]), [['This Week', '2031-11-12']])
})

test('the week can be turned to every week with a menu, and names only the schools selected', () => {
  const other = { title: 'West', status: 'normal' as const, other: true as const, days: [{ date: '2031-12-01', options: ['Chili'] }] }
  const menus = { ...MENUS, schools: [...MENUS.schools, other] }
  const pages = [-4, -1, 0, 1, 10].map(page => lunchWeek(menus, NOW, page))
  assert.deepEqual(pages.map(week => [week.dates[0], week.label, week.previous, week.next]), [
    ['2031-09-29', 'Week of Sep 29', false, true],
    ['2031-10-20', 'Week of Oct 20', true, true],
    ['2031-10-27', 'This Week', true, true],
    ['2031-11-03', 'Week of Nov 3', true, true],
    ['2032-01-05', 'Week of Jan 5', true, false],
  ])
  assert.ok(pages.every(week => week.target === '2031-10-30' && !week.schools.some(school => school.title === 'West')))
  // Its own month is there all the same.
  assert.equal(chosen(other, undefined, undefined, menus)?.options?.[0], 'Chili')
})

/** The menu of the day a school's month shows. */
const chosen = (school: LunchSchool, month?: string, date?: string, menus = MENUS) => lunchOn(school, lunchMonth(menus, school, NOW, month, date)!.shown)

test('the month opens on the target and browses only reported months and their dates', () => {
  const october = lunchMonth(MENUS, NORTH, NOW)
  assert.ok(october)
  assert.deepEqual([october.month, october.label, october.previous, october.next], ['2031-10', 'October 2031', undefined, '2031-11'])
  assert.deepEqual(october.weekdays, ['Mon', 'Tue', 'Wed', 'Thu', 'Fri'])
  // October 1, 2031 is a Wednesday.
  assert.deepEqual([weekday(october.dates[0]), ...october.dates.slice(0, 4)], [2, '2031-10-01', '2031-10-02', '2031-10-03', '2031-10-06'])
  assert.deepEqual([october.dates.length, october.dates.at(-1), october.today], [23, '2031-10-31', '2031-10-29'])
  assert.equal(october.shown, '2031-10-30')
  assert.equal(chosen(NORTH, '2031-10', '2031-10-27')?.notice, 'Early release')
  // A blank date can be chosen, and a date of another month cannot.
  assert.equal(chosen(NORTH, '2031-10', '2031-10-28'), undefined)
  assert.equal(lunchMonth(MENUS, NORTH, NOW, '2031-10', '2031-11-03')?.shown, '2031-10-30')

  const november = lunchMonth(MENUS, NORTH, NOW, october.next)
  assert.deepEqual([november?.previous, november?.next, november?.shown], ['2031-10', '2032-01', '2031-11-03'])
  // November 2031 starts on a Saturday, so its first school week starts on the 3rd.
  assert.equal(november?.dates[0], '2031-11-03')
  const january = lunchMonth(MENUS, NORTH, NOW, november?.next)
  assert.deepEqual([january?.month, january?.next, chosen(NORTH, january?.month)?.notice], ['2032-01', undefined, 'No school'])
  // A month that a refresh removed returns to the target's month.
  assert.equal(lunchMonth(MENUS, SOUTH, NOW, '2032-01')?.month, '2031-10')
  assert.equal(lunchMonth(MENUS, EAST, NOW), null)
})

test('the full publisher year range keeps a bounded month and an addressable target', () => {
  for (const date of ['0001-01-01', '0099-12-31', '0100-01-01', '9999-12-31']) {
    const menus = parsed({ target: date, schools: [{ ...SOUTH, days: [{ date, options: ['Soup'] }] }] })
    assert.ok(menus)
    const month = lunchMonth(menus, menus.schools[0], NOW)
    assert.ok(month)
    assert.ok(month.dates.length >= 20 && month.dates.length <= 23 && month.dates.every(each => each.startsWith(date.slice(0, 7))))
    assert.equal(month.shown, date)
    assert.deepEqual(lunchOn(menus.schools[0], month.shown)?.options, ['Soup'])
    assert.equal(month.weekdays[0], 'Mon')
    assert.equal(new Set(lunchWeek(menus, NOW, 0).dates).size, 5)
  }
})

test('weekend columns appear only in a month that publishes a weekend', () => {
  const school = { ...SOUTH, days: [{ date: '2031-11-01', options: ['Fair'] }, { date: '2031-12-01', options: ['Soup'] }] }
  const november = lunchMonth(MENUS, school, NOW, '2031-11')
  assert.deepEqual(november?.weekdays, ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'])
  assert.deepEqual([november?.dates[0], weekday('2031-11-01'), november?.dates.at(-1), november?.dates.length], ['2031-11-01', 5, '2031-11-30', 30])
  assert.equal(lunchMonth(MENUS, school, NOW, '2031-12')?.weekdays.length, 5)
})

const read = (path: string) => readFileSync(new URL(path, import.meta.url), 'utf8')
const source = read('../src/views/LunchDetail.svelte')

/** The component's own server render. `tab` stands in for a tap on that school. */
async function drawn(menus: LunchMenus, tab = '', access?: LunchAccess, indices: number[] = [], build = '1', fresh = true): Promise<string> {
  const start = "let tab = $state.raw('')"
  const answered = '$derived((void keys, false))'
  assert.ok(source.includes(start) && source.includes(answered))
  // SSR cannot mount or request data. Seed the exact result of the granted read
  // to check presentation separately from the gateway tests.
  const seeded = source.replace(start, `let tab = $state.raw(${JSON.stringify(tab)})`)
    .replace('$state.raw<LunchAccess>()', `$state.raw<LunchAccess>(${JSON.stringify(access)})`)
    .replace('$state.raw<number[]>([])', `$state.raw<number[]>(${JSON.stringify(indices)})`)
    .replace(answered, `$derived((void keys, ${fresh}))`)
    .replaceAll('import.meta.env.VITE_PANEL_CONTROLS', `'${build}'`)
  const { js, warnings } = compile(seeded, { filename: 'LunchDetail.svelte', generate: 'server' })
  assert.deepEqual(warnings, [])
  // The line for a first read that fails has tests of its own, and nothing has failed in a drawing.
  const code = js.code.replace("from './FirstRead.svelte'", "from 'data:text/javascript,export default () => {}'")
    .replace(/from '(svelte[^']*|\.\.[^']*)'/g, (_, name: string) =>
    `from '${name.startsWith('.') ? new URL(name, new URL('../src/views/', import.meta.url)).href : import.meta.resolve(name)}'`)
  const module = await import(`data:text/javascript,${encodeURIComponent(code)}`) as { default: Component<Record<string, unknown>> }
  const request = access ? () => assert.fail('Rendering must not send a command') : undefined
  return render(module.default, { props: { menus, key: 'menu', label: 'Lunch', now: NOW, request } }).body
    .replaceAll(/<!--[\s\S]*?-->/g, '').replaceAll(/\s+/g, ' ')
}
const words = (html: string) => html.replaceAll(/<[^>]+>/g, ' ').replaceAll(/\s+/g, ' ')

test('the week draws numbered options, includes, blanks and the stale school', async () => {
  const html = await drawn(MENUS)
  const text = words(html)
  assert.match(text, /Early release 1\. Pasta 2\. Soup Includes: Fruit &amp; Milk/)
  assert.match(text, /Stale: menus for South may be out of date\./)
  assert.match(text, /No menus are available for East\./)
  assert.equal(text.match(/No menu listed/g)?.length, 6)
  assert.equal(text.match(/Menu unavailable/g)?.length, 5)
  assert.match(text, /Menu could not be read\./)
  assert.equal(html.match(/role="cell"/g)?.length, 15)
  const fresh = await drawn({ ...MENUS, schools: [NORTH] })
  assert.doesNotMatch(words(fresh), /Stale|unavailable/)
})

test('a school tab draws its month, disables months it does not hold and reads out the chosen day', async () => {
  const north = await drawn(MENUS, 'North')
  assert.match(north, /data-testid="lunch-previous-menu"[^>]*disabled/)
  assert.doesNotMatch(north, /data-testid="lunch-next-menu"[^>]*disabled/)
  assert.match(north, /lunch-previous-menu.*lunch-next-menu.*lunch-month-menu/s, 'the name of a month, long or short, moves no arrow')
  assert.match(north, /data-testid="school-day-menu-2031-10-30"[^>]*aria-pressed="true"/)
  assert.match(words(north), /Thursday, October 30 North 1\. Rice &amp; beans/)
  // October 1 stands under Wednesday, and the rest follow it. The days of this week are marked.
  const cells = [...north.matchAll(/<button[^>]*data-testid="school-day-menu-([\d-]+)"[^>]*>/g)]
  assert.match(north, /Fri<\/span> *<span[^>]*><\/span><span[^>]*><\/span> *<button[^>]*school-day-menu-2031-10-01"/)
  assert.deepEqual(cells.filter(([tag]) => tag.includes('data-week="current"')).map(([, date]) => date.slice(8)), ['27', '28', '29', '30', '31'])
  assert.deepEqual(cells.filter(([tag]) => tag.includes('aria-current="date"')).map(([, date]) => date), ['2031-10-29'])
  assert.match(words(await drawn(MENUS, 'South')), /South Stale 1\. Salad/)
  assert.match(words(await drawn(MENUS, 'East')), /No dated menus reported for East\./)
  // A school that is no longer selected returns to the week.
  assert.match(await drawn(MENUS, 'Gone'), /data-testid="lunch-week-menu"/)
})

test('a school nobody selected has a tab and a month of its own, and no part in the week', async () => {
  const other = { title: 'West', status: 'stale' as const, other: true as const, days: [{ date: '2031-10-30', options: ['Chili'] }] }
  const menus = { ...MENUS, schools: [NORTH, other] }
  const week = await drawn(menus)
  assert.match(week, /<button[^>]*>West<\/button>/)
  assert.doesNotMatch(words(week), /Chili|Stale/)
  assert.equal(week.match(/role="cell"/g)?.length, 5)
  assert.match(words(await drawn(menus, 'West')), /Thursday, October 30 West Stale 1\. Chili/)
  // Its published months can be sent for, like those of the others.
  const access = { ...ACCESS, months: [{ title: 'West', month: '2031-10', previous: true, next: true }] }
  const fresh = { ...menus, schools: [NORTH, { ...other, status: 'normal' as const }] }
  assert.match(await drawn(fresh, 'West', access), /data-testid="lunch-load-next-menu"/)
})

test('local browsing stays available without controls and the view has no direct relay path', async () => {
  const viewer = await drawn(MENUS, 'North')
  assert.doesNotMatch(viewer, /lunch-load-|lunch-settings-|lunch-save-|type="checkbox"/)
  assert.match(viewer, /lunch-next-menu/)
  // The viewer build has no settings, whatever it is given.
  assert.equal(await drawn(MENUS, 'North', ACCESS, [], '0'), await drawn(MENUS, 'North', undefined, [], '0'))
  const browse = source.match(/function browse[^{]+\{[^}]+\}/)?.[0]
  assert.ok(browse)
  assert.doesNotMatch(browse, /run\(|request\(/)
  assert.doesNotMatch(source, /fetch|callService|relay|session|send\(/)
  const detail = read('../src/views/SchoolDetail.svelte')
  assert.match(detail, /\{#if entry\.lunchMenus\}\s*<LunchDetail menus=\{entry\.lunchMenus\}/)
})

test('a local draft can switch to another school but never remove the last one', () => {
  const was = [1]
  assert.deepEqual(lunchChoice(was, 1), [1])
  const both = lunchChoice(was, 0)
  assert.deepEqual(both, [0, 1])
  assert.deepEqual(lunchChoice(both, 1), [0])
  assert.deepEqual(was, [1])
  assert.deepEqual(both, [0, 1])
})

test('a newly published month is addressable even before the first dated menu arrives', () => {
  const base = { ...NORTH, days: NORTH.days.slice(0, 4) }
  const shown = lunchMonth(MENUS, base, NOW, '2032-02', undefined, '2032-02')
  assert.equal(shown?.month, '2032-02')
  assert.equal(shown?.previous, '2031-10')
  assert.equal(lunchOn(base, shown!.shown), undefined)
  assert.equal(lunchMonth(MENUS, base, NOW, '2032-02')?.month, '2031-10')
})

const ACCESS: LunchAccess = {
  revision: 'revision',
  months: [{ title: 'North', month: '2031-10', previous: true, next: false }],
}

test('published links belong to the selected school and are separate from local month arrows', async () => {
  const granted = await drawn(MENUS, 'North', ACCESS)
  assert.match(granted, /lunch-settings-menu/)
  assert.match(granted, /Before October 2031/)
  assert.doesNotMatch(granted, /data-testid="lunch-load-previous-menu"[^>]*disabled/)
  assert.match(granted, /data-testid="lunch-load-next-menu"[^>]*disabled/)
  assert.match(granted, /data-testid="lunch-previous-menu"[^>]*disabled/)
  assert.doesNotMatch(granted, /data-testid="lunch-next-menu"[^>]*disabled/)
  assert.doesNotMatch(await drawn(MENUS, 'South', ACCESS), /lunch-load-/)
  assert.doesNotMatch(granted, /type="checkbox"/)
})

test('only Settings lists other eligible schools and requires an explicit change to save', async () => {
  const menus = { ...MENUS, schools: [NORTH] }
  const editor = { ...ACCESS, choices: [{ title: 'North', selected: true }, { title: 'South', selected: false }] }
  const html = await drawn(menus, '', editor, [0])
  assert.match(html, /<input[^>]*disabled[^>]*> North/)
  assert.match(html, /<input[^>]*> South/)
  assert.match(html, /<button[^>]*disabled[^>]*data-testid="lunch-save-menu"/)
  assert.doesNotMatch(html, /lunch-week-menu|lunch-load-|lunch-month-menu/)
  // A swipe may close the sheet until a tick would be lost with it.
  assert.doesNotMatch(html, /data-unsaved/)
  const changed = await drawn(menus, '', editor, [0, 1])
  assert.match(changed, /<fieldset class="lunch-settings[^"]*" data-unsaved="">/)
  assert.doesNotMatch(changed, /<button[^>]*disabled[^>]*data-testid="lunch-save-menu"/)
  assert.match(changed, /Save schools/)
  // Until a new connection has answered, everything stays in its place and nothing can be sent.
  const waits = await drawn(menus, '', editor, [0, 1], '1', false)
  for (const key of ['settings', 'save']) assert.match(waits, new RegExp(`<button[^>]*disabled=""[^>]*data-testid="lunch-${key}-menu"|data-testid="lunch-${key}-menu"[^>]*disabled=""`))
  assert.equal(waits.replaceAll(' disabled=""', ''), changed.replaceAll(' disabled=""', ''))
  assert.match(waits, /<fieldset class="lunch-settings[^"]*" data-unsaved="">/)
  const stale = await drawn({ ...menus, schools: [SOUTH] }, '', editor, [0, 1])
  assert.match(stale, /<fieldset[^>]*disabled/)
  assert.match(stale, /The school list changed/)
})
