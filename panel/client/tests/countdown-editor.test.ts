import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import {
  changed, cleanDraft, countdownChannel, previewText, validDraft, type Change, type Draft, type Settings, type Unsure,
} from '../src/core/countdown-editor.ts'
import type { Keys } from '../src/core/first-read.ts'

// The form comes from the gateway. Its tests/test_countdown_actions.py holds this file.
const form = JSON.parse(readFileSync(new URL('countdown/form.json', import.meta.url), 'utf8')) as Pick<Settings, 'fields' | 'sliders' | 'fresh'>

function countdown(prompt: string) {
  return {
    key: 'a'.repeat(24), remaining: 'NOW', generating: false, expired: false, art: null,
    draft: { ...form.fresh, title: 'Picnic', target: '2028-02-29T12:00', prompt },
  }
}

const base: Settings = { revision: 'b'.repeat(24), seconds: 30, canAdd: true, rows: [], ...form }
const valid = (draft: Draft) => validDraft(draft, base)
const prompt = ' ' + 'Sky '.repeat(4095) + '🌞\n'

test('read and edit preserve all 16384 prompt units, including line breaks and outer spaces', async () => {
  assert.equal(prompt.length, 16384)
  const initial = countdown(prompt)
  const next = { ...initial, draft: { ...initial.draft, title: 'Lunch' } }
  let sent: unknown
  const channel = countdownChannel({ epoch: 1, back: false }, async (_, __, body) => {
    if (body.op === 'read') return { ...base, rows: [initial] }
    sent = body
    return { requested: true, ...base, revision: 'c'.repeat(24), rows: [next], said: 'Countdown saved.' }
  })
  const before = await channel.read()
  const row = before.rows[0]
  assert.equal(row.draft.prompt, prompt)
  assert.ok(!changed(row, cleanDraft(row.draft)))
  const change = { op: 'edit', key: row.key, draft: cleanDraft({ ...row.draft, title: 'Lunch' }) } as const
  const after = await channel.submit(before, change)
  assert.deepEqual(sent, { ...change, draft: next.draft, revision: base.revision })
  assert.deepEqual([after.said, after.rows], ['Countdown saved.', [next]])
})

test('the preview counts to the date in the form, by the clock at home', () => {
  const now = Date.parse('2028-03-01T17:00:30Z') // noon in New York, before the clocks change
  assert.equal(previewText('2028-03-02T13:05', now), '1D 1H 4M')
  // After the change the same hour comes one hour sooner.
  assert.equal(previewText('2028-03-15T12:00', now), '13D 22H 59M')
  assert.equal(previewText('2028-03-01T12:00', now), 'NOW')
  assert.equal(previewText('2028-02-20T12:00', now), 'EXPIRED')
  assert.equal(previewText('', now), '15D 5H 23M')
})

test('a person may write anything up to what one request may carry', () => {
  const { draft } = countdown('Sky '.repeat(258) + '\n\t' + 'Wind '.repeat(352) + '🌞')
  assert.ok(valid(draft))
  for (const words of ['Party at 7 p.m.', 'Trip, e.g. beach', 'https://example.invalid', 'Mom & Dad <3', '👨‍👩‍👧 reunion', 'x'.repeat(255)]) {
    assert.ok(valid({ ...draft, title: words, subtitle: words, prompt: draft.prompt + words }), words)
  }
  // What is no text at all is refused by the gateway, which has the test for it.
  for (const long of [{ title: 'x'.repeat(256) }, { subtitle: 'x'.repeat(256) }]) assert.ok(!valid({ ...draft, ...long }))
  assert.ok(!valid({ ...draft, title: '  ' }))
  assert.ok(!valid({ ...draft, prompt: prompt + '!' }))
})

test('a saved row without a date opens, and only saving it needs one', async () => {
  const saved = countdown('Meadow')
  const [row] = (await countdownChannel({ epoch: 1, back: false }, async () => ({ ...base, rows: [{ ...saved, draft: { ...saved.draft, target: '' } }] })).read()).rows
  assert.equal(row.draft.target, '')
  assert.ok(!valid(row.draft))
  assert.ok(valid({ ...row.draft, target: '2028-02-29T12:00' }))
  // The browser's own field gives a whole date or none, and a year of five digits.
  for (const target of ['', '12028-02-29T12:00']) assert.ok(!valid({ ...row.draft, target }))
})

test('every field that the gateway sends is a draft that can be changed, and unsaved text is told from saved text', () => {
  const row = countdown('Meadow')
  assert.ok(!changed(row, row.draft))
  // Spaces around a title are no change, because they are not sent.
  assert.ok(!changed(row, { ...row.draft, title: ' Picnic ' }))
  for (const { key } of form.fields) assert.ok(changed(row, { ...row.draft, [key]: row.draft[key] + '9' }), key)
  for (const [key, , min] of form.sliders) assert.ok(changed(row, { ...row.draft, style: { ...row.draft.style, [key]: min } }), key)
  for (const style of [{ color: '#010203' }, { shadow: false }]) assert.ok(changed(row, { ...row.draft, style: { ...row.draft.style, ...style } }))
})

const lunch: Change = { op: 'interval', seconds: 10 }
const refusal = (error: Error) => error.message

test('accepted is not made: without a word of what the publisher shows, a change is not confirmed', async () => {
  // So answers an older gateway, and this one when nothing shows the change in time.
  const channel = countdownChannel({ epoch: 1, back: false }, async () => ({ requested: true }))
  assert.equal(await channel.submit(base, lunch).then(() => 'made', refusal), 'unconfirmed')
})

test('after a lost link the first reading asks once what became of the change', async () => {
  const keys: Keys = { epoch: 1, back: false }
  const unsure: Unsure = {}
  const row = countdown('Meadow')
  const change: Change = { op: 'edit', key: row.key, draft: { ...row.draft, title: 'Lunch' } }
  const never = countdownChannel(keys, () => new Promise(() => {}), unsure)
  void never.submit({ ...base, rows: [row, { ...row, key: 'd'.repeat(24) }] }, change)
  keys.over = true
  for (const [said, lost] of [['Countdown saved.', false], [undefined, true]] as const) {
    const asked: object[] = []
    const own: Unsure = { ...unsure }
    let fails = 1
    const next = countdownChannel({ epoch: 2, back: true }, async (_, __, body) => {
      asked.push(JSON.parse(JSON.stringify(body)))
      if (fails--) throw new Error('busy')
      return { ...base, said }
    }, own)
    await assert.rejects(next.read(), { message: 'busy' })
    const model = await next.read()
    assert.deepEqual([model.said, model.lost], [said, lost])
    // The gateway may be another one by now, so it gets the change as it was, and the rows that were there.
    const question: object = { op: 'read', sent: { ...change, rows: [row.key, 'd'.repeat(24)] } }
    assert.deepEqual(asked, [question, question], 'a reading that fails leaves the question')
    fails = 0
    assert.equal((await next.read()).lost, false)
    assert.deepEqual(asked[2], { op: 'read' })
  }
})

test('a reading that was on its way before a change does not answer for it', async () => {
  let answer: (model: unknown) => void = () => {}
  const unsure: Unsure = {}
  const channel = countdownChannel({ epoch: 1, back: false }, (_, __, { op }) => new Promise(done => { if (op === 'read') answer = done }), unsure)
  const reading = channel.read()
  void channel.submit(base, lunch)
  answer(base)
  assert.equal((await reading).lost, false)
  assert.deepEqual(unsure.sent, { ...lunch, rows: [] }, 'what became of the change is still to be found out')
})

test('a refused change is over: nothing is read or asked for it', async () => {
  for (const [code, open] of [['rejected', false], ['conflict', true], ['busy', true], ['unconfirmed', true]] as const) {
    const asked: unknown[] = []
    const unsure: Unsure = {}
    const channel = countdownChannel({ epoch: 1, back: false }, async (_, __, { op }) => {
      asked.push(op)
      throw new Error(code)
    }, unsure)
    await assert.rejects(channel.submit(base, lunch), { message: code })
    assert.deepEqual([asked, !!unsure.sent], [['interval'], open], code)
  }
})

test('an older gateway sends no form, which is a reading that failed', async () => {
  const older: Partial<Settings> = { ...base }
  delete older.fields
  await assert.rejects(countdownChannel({ epoch: 1, back: false }, async () => older).read(), { message: 'unavailable' })
})

test('a change ends with its session, and a next one with the same number does not finish it', async () => {
  const keys: Keys = { epoch: 1, back: false }
  const sent: unknown[] = []
  let answer: (model: unknown) => void = () => {}
  const channel = countdownChannel(keys, (_, epoch, { op }) => {
    sent.push([epoch, op])
    // As `cardRequest` does with the number of the session that is there now.
    return epoch === 1 ? new Promise(done => { answer = done }) : Promise.reject(new Error('unavailable'))
  })
  let heard: unknown = 'nothing'
  void channel.submit(base, lunch).then(value => { heard = value }, (error: unknown) => { heard = error })
  keys.over = true
  answer({ ...base, said: 'Interval saved.' })
  await new Promise(setImmediate)
  assert.equal(heard, 'nothing')
  void channel.read().catch(() => {})
  assert.deepEqual(sent, [[1, 'interval'], [NaN, 'read']], 'which no session accepts')
})
