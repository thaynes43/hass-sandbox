import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import { noticeControl, OFF, type ControlView } from '../src/core/notice-control.ts'
import { faultText } from '../src/core/notice-tile.ts'
import type { Notice } from '../src/core/notice-view.ts'

const A: Notice = { text: 'Sample one', active: true, createdAt: 100 }
const B: Notice = { text: 'Sample two', active: false, createdAt: 200 }

/** The server's side of the contract, with one shared rotation. */
function desk(paused = false) {
  const server = { paused, sent: [] as Record<string, unknown>[], fail: {} as Record<string, string> }
  const views: ControlView[] = []
  let dismissed = 0
  const control = noticeControl(async (body) => {
    server.sent.push(body)
    const code = server.fail[String(body.op)]
    if (code) throw new Error(code)
    if (body.op === 'pause') server.paused = body.paused === true
    return { paused: server.paused, resumeAt: null, count: 2, notice: null }
  }, (view) => views.push(view), () => (dismissed += 1))
  return { server, control, views, last: () => views.at(-1) ?? OFF, dismissed: () => dismissed, ops: () => server.sent.map((body) => body.op === 'pause' ? `pause:${body.paused}` : body.op) }
}

async function opened(paused = false) {
  const d = desk(paused)
  await d.control.open()
  d.server.sent.length = 0
  return d
}

test('an answer that is no state is not known to have worked', async () => {
  for (const raw of [null, [], 'ok', {}, { paused: 'true', notice: null }, { notice: null }]) {
    const views: ControlView[] = []
    let answer: unknown = { paused: false, notice: null }
    const control = noticeControl(async () => answer, (view) => views.push(view))
    await control.open()
    answer = raw
    await control.setPaused(true)
    assert.equal(views.at(-1)?.note, faultText(new Error('unconfirmed')), JSON.stringify(raw))
    await assert.rejects(noticeControl(async () => raw, () => {}).open(), /unconfirmed/)
  }
})

test('every failure has plain words and an unknown one never shows its detail', () => {
  assert.match(faultText(new Error('conflict')), /nothing was sent/)
  assert.match(faultText(new Error('unconfirmed')), /Not confirmed/)
  for (const odd of [new Error('unavailable'), new Error('private detail'), new Error('constructor'), 'conflict', null]) {
    assert.equal(faultText(odd), 'Not available right now.')
  }
})

test('a failed or unreadable first read leaves the sheet read only', async () => {
  const d = desk()
  d.server.fail.read = 'unavailable'
  await assert.rejects(d.control.open(), /unavailable/, 'the sheet asks again')
  assert.deepEqual(d.last(), OFF)
  await d.control.setPaused(true)
  d.control.arm(A)
  await d.control.confirm()
  assert.deepEqual(d.ops(), ['read'])
})

test('pause and resume ask for a state, once, and a failure is worded and not repeated', async () => {
  const d = await opened()
  await Promise.all([d.control.setPaused(true), d.control.setPaused(true)])
  assert.deepEqual(d.ops(), ['pause:true'])
  assert.deepEqual(d.last(), { phase: 'ready', target: null, note: '' })
  d.server.fail.pause = 'unconfirmed'
  await d.control.setPaused(false)
  assert.equal(d.ops().length, 2)
  assert.match(d.last().note, /Not confirmed/)
})

test('the question sends nothing, and the second tap sends the notice it names, once', async () => {
  const d = await opened()
  d.control.arm(A)
  assert.deepEqual(d.ops(), [])
  assert.deepEqual(d.last(), { phase: 'confirm', target: A, note: '' })
  await Promise.all([d.control.confirm(), d.control.confirm()])
  assert.deepEqual(d.server.sent, [{ op: 'clear', text: 'Sample one', createdAt: 100 }])
  assert.equal(d.dismissed(), 1)
  assert.deepEqual(d.last(), { phase: 'ready', target: null, note: 'Dismissed on every display.' })
  // One without a time is named without it.
  d.control.arm({ text: 'Sample three', active: true })
  await d.control.confirm()
  assert.deepEqual(d.server.sent[1], { op: 'clear', text: 'Sample three', createdAt: null })
})

// It used to pause every display for its question. Closed too early or towards a room, the sheet could not take that back.
test('a question that is closed, kept or taken back leaves no display standing', async () => {
  for (const leave of [
    (d: ReturnType<typeof desk>) => d.control.keep(), (d: ReturnType<typeof desk>) => d.control.close(),
    (d: ReturnType<typeof desk>) => d.control.follow([B]),
  ]) {
    for (const paused of [false, true]) {
      const d = await opened(paused)
      d.control.arm(A)
      leave(d)
      assert.deepEqual([d.ops(), d.server.paused], [[], paused])
    }
  }
})

test('only a question can be answered', async () => {
  const d = await opened()
  await d.control.confirm()
  d.control.arm(A)
  d.control.arm(B)
  assert.equal(d.last().target, A, 'a second press does not change the notice under the first')
  await d.control.setPaused(true)
  d.control.keep()
  await d.control.confirm()
  assert.deepEqual(d.ops(), [])
  assert.deepEqual(d.last(), { phase: 'ready', target: null, note: '' })
})

test('a dismissal goes out once although the sheet closes, and then tells nobody', async () => {
  const d = await opened()
  d.control.arm(A)
  const sent = d.control.confirm()
  d.control.close()
  const { length } = d.views
  await sent
  assert.deepEqual(d.ops(), ['clear'])
  assert.deepEqual([d.dismissed(), d.views.length], [0, length])
})

test('the question stays while the displays turn, and goes with its notice', async () => {
  const d = await opened()
  // It leaves the list before the answer comes. That is no question any more, and takes nothing back.
  d.control.arm(B)
  const sent = d.control.confirm()
  d.control.follow([A])
  assert.deepEqual(d.last(), { phase: 'busy', target: B, note: '' })
  await sent
  d.server.sent.length = 0
  d.control.follow([A, B])
  d.control.arm(A)
  d.control.follow([{ ...A, active: false }, { ...B, active: true }])
  assert.deepEqual([d.last().phase, d.dismissed()], ['confirm', 1])
  // The same words from another time are another notice. Whoever stayed on this one is with the displays again.
  d.control.follow([{ ...A, createdAt: 101 }, B])
  assert.deepEqual([d.last().phase, d.dismissed()], ['ready', 2])
  assert.match(d.last().note, /no longer there, so nothing was dismissed/)
  await d.control.confirm()
  assert.deepEqual(d.ops(), [])
})

test('a refused or unconfirmed dismissal is said, never repeated and never called done', async () => {
  for (const code of ['conflict', 'unconfirmed', 'busy', 'unavailable']) {
    const d = await opened()
    d.server.fail.clear = code
    d.control.arm(A)
    await d.control.confirm()
    assert.deepEqual(d.ops(), ['clear'], code)
    if (code === 'conflict') assert.match(d.last().note, /^Nothing was dismissed\./)
    else assert.equal(d.last().note, faultText(new Error(code)))
    assert.equal(d.dismissed(), 0)
  }
})

const read = (name: string) => readFileSync(new URL(`../src/views/${name}.svelte`, import.meta.url), 'utf8')

test('the action row compiles clean, keeps its styles and names no upstream service or entity', () => {
  const source = read('NoticeActions')
  const { warnings, css } = compile(source, { filename: 'NoticeActions.svelte', generate: 'client' })
  assert.deepEqual(warnings.map((warning) => warning.code), [])
  for (const rule of (css?.code ?? '').split('}').filter((part) => part.includes('{'))) assert.match(rule.split('{')[0], /\.svelte-[a-z0-9]+/)
  assert.doesNotMatch(source + readFileSync(new URL('../src/core/notice-control.ts', import.meta.url), 'utf8'),
    /dashboard_notify|script\.|sensor\.|setTimeout|setInterval|fetch\(|https?:|localStorage|\{@html/)
})

test('each session has actions of its own in the sheet, beside one list only', () => {
  const source = read('NoticeDetail')
  assert.doesNotMatch(source, /[eE]poch/)
  assert.match(source, /const keys = import\.meta\.env\.VITE_PANEL_CONTROLS === '1' \? sheetKeys\(link\) : undefined/)
  assert.match(source, /\{#if import\.meta\.env\.VITE_PANEL_CONTROLS === '1' && controlled && \$keys\}\s*\{#key \$keys\}\s*<NoticeActions\s+keys=\{\$keys\}/)
  assert.match(read('NoticeActions'), /const \{ epoch \} = untrack\(\(\) => keys\)/)
  assert.match(read('NoticeActions'), /if \(cardEpoch\(\) !== epoch\) throw new Error\('unavailable'\)/)
})
