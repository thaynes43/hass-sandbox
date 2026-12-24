import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { compile } from 'svelte/compiler'
import { noticeControl, OFF, parseNoticeState, type ControlView, type Live } from '../src/core/notice-control.ts'
import { faultText } from '../src/core/notice-tile.ts'

const TOKEN = 'a'.repeat(32)
const OTHER = 'b'.repeat(32)
const A: Live = { paused: false, text: 'Sample one', createdAt: 100 }
const B: Live = { paused: false, text: 'Sample two', createdAt: 200 }

/** The server's side of the contract, with one shared rotation. */
function desk(paused = false) {
  const server = {
    paused, live: A, dismissible: true, sent: [] as Record<string, unknown>[], fail: {} as Record<string, string>,
    /** Runs as a request arrives, before it is answered. */
    arrives: (() => {}) as (body: Record<string, unknown>) => void,
  }
  const views: ControlView[] = []
  let dismissed = 0
  const control = noticeControl(async (body) => {
    server.sent.push(body)
    server.arrives(body)
    const code = server.fail[String(body.op)]
    if (code) throw new Error(code)
    if (body.op === 'pause') server.paused = body.paused === true
    const notice = body.op === 'dismiss' ? null
      : { token: server.live === A ? TOKEN : OTHER, text: server.live.text, createdAt: server.live.createdAt, dismissible: server.paused && server.dismissible }
    return { paused: server.paused, resumeAt: null, count: 2, notice }
  }, (view) => views.push(view), () => (dismissed += 1))
  return { server, control, views, last: () => views.at(-1) ?? OFF, dismissed: () => dismissed, ops: () => server.sent.map((body) => body.op === 'pause' ? `pause:${body.paused}` : body.op) }
}

async function opened(paused = false) {
  const d = desk(paused)
  await d.control.open()
  d.server.sent.length = 0
  return d
}

test('only a well-formed answer is a state', () => {
  const notice = { token: TOKEN, text: 'Sample one', dismissible: true }
  assert.deepEqual(parseNoticeState({ paused: true, notice }), { paused: true, notice })
  assert.deepEqual(parseNoticeState({ paused: false, notice: null }), { paused: false, notice: null })
  for (const raw of [null, [], 'ok', {}, { paused: 'true', notice }, { paused: true }, { paused: true, notice: [] },
    { paused: true, notice: { ...notice, token: 'id-1' } }, { paused: true, notice: { ...notice, text: '' } },
    { paused: true, notice: { ...notice, dismissible: 1 } }]) assert.equal(parseNoticeState(raw), null, JSON.stringify(raw))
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
  await d.control.arm(A)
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

test('one tap never dismisses: it holds rotation and names the notice, and the second tap sends that token', async () => {
  const d = await opened()
  await d.control.arm(A)
  assert.deepEqual(d.ops(), ['read', 'pause:true'])
  assert.equal(d.last().phase, 'confirm')
  assert.equal(d.last().target?.text, 'Sample one')
  await Promise.all([d.control.confirm(), d.control.confirm()])
  assert.deepEqual(d.server.sent[2], { op: 'dismiss', notice: TOKEN })
  // Rotation was paused only for this, so it turns again.
  assert.deepEqual(d.ops(), ['read', 'pause:true', 'dismiss', 'pause:false'])
  assert.equal(d.dismissed(), 1)
  assert.deepEqual(d.last(), { phase: 'ready', target: null, note: 'Dismissed on every display.' })
})

test('a pause someone else made is left alone', async () => {
  const d = await opened(true)
  await d.control.arm(A)
  await d.control.confirm()
  assert.deepEqual(d.ops(), ['read', 'dismiss'])
  assert.equal(d.server.paused, true)
})

test('keep, and closing the sheet, undo only the pause made for the question', async () => {
  for (const leave of ['keep', 'close'] as const) {
    const d = await opened()
    await d.control.arm(A)
    await d.control[leave]()
    assert.deepEqual(d.ops(), ['read', 'pause:true', 'pause:false'], leave)
    await d.control.confirm()
    assert.ok(!d.ops().includes('dismiss'))
  }
})

test('closing while rotation is being held never leaves it paused or asks a question', async () => {
  const d = await opened()
  d.server.arrives = (body) => { if (body.op === 'pause' && body.paused) void d.control.close() }
  await d.control.arm(A)
  assert.deepEqual(d.ops(), ['read', 'pause:true', 'pause:false'])
  assert.ok(!d.views.some((view) => view.phase === 'confirm'))
})

test('a display that moved before it was held is not asked about', async () => {
  const d = await opened()
  d.server.arrives = (body) => { if (body.op === 'pause') d.server.live = B }
  await d.control.arm(A)
  assert.equal(d.last().phase, 'ready')
  assert.match(d.last().note, /changed first/)
  assert.deepEqual(d.ops(), ['read', 'pause:true', 'pause:false'])
})

test('two notices with the same words are not taken for each other', async () => {
  const d = await opened(true)
  await d.control.arm({ ...A, createdAt: 101 })
  assert.equal(d.last().phase, 'ready')
  assert.deepEqual(d.ops(), ['read'])
})

test('a notice about to end is not offered for dismissal', async () => {
  const d = await opened(true)
  d.server.dismissible = false
  await d.control.arm(A)
  assert.equal(d.last().phase, 'ready')
  assert.match(d.last().note, /about to end/)
})

test('another display changing the notice takes the question back', async () => {
  const d = await opened()
  await d.control.follow(A)
  await d.control.arm(A)
  // The feed trails the pause: still turning, then paused. Neither is a change of notice.
  await d.control.follow(A)
  await d.control.follow({ ...A, paused: true })
  assert.equal(d.last().phase, 'confirm')
  await d.control.follow({ ...B, paused: true })
  assert.equal(d.last().phase, 'ready')
  assert.match(d.last().note, /nothing was dismissed/)
  await d.control.confirm()
  assert.deepEqual(d.ops(), ['read', 'pause:true', 'pause:false'])
})

test('another display resuming takes the question back and is not overruled', async () => {
  const d = await opened()
  await d.control.arm(A)
  await d.control.follow({ ...A, paused: true })
  await d.control.follow(A)
  assert.equal(d.last().phase, 'ready')
  assert.deepEqual(d.ops(), ['read', 'pause:true'])
})

test('a refused or unconfirmed dismissal is said, never repeated and never called done', async () => {
  for (const code of ['conflict', 'unconfirmed', 'busy', 'unavailable']) {
    const d = await opened()
    d.server.fail.dismiss = code
    await d.control.arm(A)
    await d.control.confirm()
    assert.deepEqual(d.ops(), ['read', 'pause:true', 'dismiss', 'pause:false'], code)
    assert.equal(d.last().note, faultText(new Error(code)))
    assert.equal(d.dismissed(), 0)
  }
})

test('a rotation that could not be resumed is not hidden behind the result', async () => {
  const d = await opened()
  await d.control.arm(A)
  d.server.fail.pause = 'unconfirmed'
  await d.control.confirm()
  assert.equal(d.last().note, 'Dismissed on every display. Rotation may still be paused.')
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
  assert.match(source, /const keys = import\.meta\.env\.VITE_PANEL_CONTROLS === '1' \? sheetKeys\(link, 'notice'\) : undefined/)
  assert.match(source, /\{#if import\.meta\.env\.VITE_PANEL_CONTROLS === '1' && controlled && \$keys\}\s*\{@const onDisplay = [^}]+\}\s*\{#key \$keys\}\s*<NoticeActions\s+keys=\{\$keys\}/)
  assert.match(read('NoticeActions'), /const \{ epoch, back \} = untrack\(\(\) => keys\)/)
  assert.match(read('NoticeActions'), /if \(cardEpoch\(\) !== epoch\) throw new Error\('unavailable'\)/)
})
