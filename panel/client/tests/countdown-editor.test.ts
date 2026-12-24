import assert from 'node:assert/strict'
import test from 'node:test'
import {
  changed, cleanDraft, countdownChannel, newDraft, observed, previewText, validDraft, type Change, type EditorRow, type Settings,
} from '../src/core/countdown-editor.ts'
import type { Keys } from '../src/core/first-read.ts'

function countdown(prompt: string) {
  return {
    key: 'a'.repeat(24), remaining: 'NOW', generating: false, expired: false, art: null,
    draft: { ...newDraft(), title: 'Picnic', target: '2028-02-29T12:00', prompt },
  }
}

const base = { revision: 'b'.repeat(24), seconds: 30, canAdd: true }
const prompt = ' ' + 'Sky '.repeat(4095) + '🌞\n'

test('read and edit preserve all 16384 prompt units, including line breaks and outer spaces', async () => {
  assert.equal(prompt.length, 16384)
  const initial = countdown(prompt)
  const next = { ...initial, draft: { ...initial.draft, title: 'Lunch' } }
  let sent: unknown
  const channel = countdownChannel({ epoch: 1, back: false }, async (_, __, body) => {
    if (body.op === 'read') return sent
      ? { ...base, revision: 'c'.repeat(24), rows: [next] }
      : { ...base, rows: [initial] }
    sent = body
    return { requested: true }
  })
  const before = await channel.read()
  const row = before.rows[0]
  assert.equal(row.draft.prompt, prompt)
  assert.ok(!changed(row, cleanDraft(row.draft)))
  const change = { op: 'edit', key: row.key, draft: cleanDraft({ ...row.draft, title: 'Lunch' }) } as const
  const result = await channel.submit(before, change, async () => {})
  assert.deepEqual(sent, { ...change, draft: next.draft, revision: base.revision })
  assert.equal(result.result, 'saved')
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
  assert.ok(validDraft(draft))
  for (const words of ['Party at 7 p.m.', 'Trip, e.g. beach', 'https://example.invalid', 'Mom & Dad <3', '👨‍👩‍👧 reunion', 'x'.repeat(255)]) {
    assert.ok(validDraft({ ...draft, title: words, subtitle: words, prompt: draft.prompt + words }), words)
  }
  // What is no text at all is refused by the gateway, which has the test for it.
  for (const long of [{ title: 'x'.repeat(256) }, { subtitle: 'x'.repeat(256) }]) assert.ok(!validDraft({ ...draft, ...long }))
  assert.ok(!validDraft({ ...draft, title: '  ' }))
  assert.ok(!validDraft({ ...draft, prompt: prompt + '!' }))
})

test('a saved row without a date opens, and only saving it needs one', async () => {
  const saved = countdown('Meadow')
  const [row] = (await countdownChannel({ epoch: 1, back: false }, async () => ({ ...base, rows: [{ ...saved, draft: { ...saved.draft, target: '' } }] })).read()).rows
  assert.equal(row.draft.target, '')
  assert.ok(!validDraft(row.draft))
  assert.ok(validDraft({ ...row.draft, target: '2028-02-29T12:00' }))
  for (const target of ['soon', '2027-02-29T12:00', '12028-02-29T12:00']) assert.ok(!validDraft({ ...row.draft, target }))
})

test('a locked row says why, cannot confirm an edit to empty text, and its deletion is confirmed as any other', async () => {
  const locked = { ...countdown(''), locked: 'Too long to edit here' }
  const other = { ...countdown(prompt), key: 'd'.repeat(24) }
  const channel = countdownChannel({ epoch: 1, back: false }, async () => ({ ...base, rows: [locked, other] }))
  const after = await channel.read()
  assert.deepEqual(after.rows.map(row => row.locked), ['Too long to edit here', undefined])
  const before = { ...base, revision: 'c'.repeat(24), rows: [countdown('Earlier'), other] }
  assert.equal(observed(before, after, { op: 'edit', key: locked.key, draft: locked.draft }), undefined)
  const gone = { ...after, revision: 'e'.repeat(24), rows: [other] }
  assert.equal(observed(after, gone, { op: 'delete', key: locked.key, confirm: true }), 'saved')
  assert.equal(observed(after, { ...gone, rows: [locked, other] }, { op: 'delete', key: locked.key, confirm: true }), undefined)
})

test('after a lost link the first reading tells whether a change was made', () => {
  const some = (n: number): EditorRow => ({
    key: String(n).repeat(24), remaining: '', expired: false, generating: false, art: null,
    draft: { ...newDraft(), title: `Trip ${n}`, target: '2031-06-12T18:15' },
  })
  const [one, two] = [some(1), some(2)]
  // The gateway may have started again meanwhile: the rows keep their keys, and the revision is another one.
  const at = (rows: EditorRow[], revision = 'b', seconds = 30): Settings => ({ revision: revision.repeat(24), seconds, canAdd: true, rows })
  const draft = { ...one.draft, title: 'Longer trip' }
  const [edit, add, remove, interval]: Change[] = [
    { op: 'edit', key: one.key, draft }, { op: 'add', draft, generate: false }, { op: 'delete', key: one.key, confirm: true }, { op: 'interval', seconds: 45 },
  ]
  for (const [change, next] of [
    [edit, at([{ ...one, draft }, two])], [add, at([one, two, { ...some(3), draft }])], [remove, at([two])], [interval, at([one, two], 'b', 45)],
  ] as const) {
    assert.equal(observed(at([one, two], 'a'), next, change), 'saved', change.op)
    assert.equal(observed(at([one, two], 'a'), at([one, two]), change), undefined, `${change.op}: nothing has changed`)
  }
  // Somebody else's change is not taken for it, and a twin that was there before does not prove an add.
  const other = { ...one, draft: { ...one.draft, title: 'Not that' } }
  assert.equal(observed(at([one, two], 'a'), at([one]), remove), undefined, 'another row was removed')
  for (const change of [edit, remove]) assert.equal(observed(at([one, two], 'a'), at([other, two]), change), undefined, change.op)
  assert.equal(observed(at([{ ...one, draft }, two], 'a'), at([{ ...one, draft }, two]), add), undefined)
})

test('a reading that fails after an accepted change is tried again, and is never taken for a refusal', async () => {
  // Another display has its turn (429), or the reading is refused (422): neither says anything about the change.
  const after = async (...failures: string[]) => {
    const asked: unknown[] = []
    const channel = countdownChannel({ epoch: 1, back: false }, async (_, __, { op }) => {
      asked.push(op)
      if (op !== 'read') return { requested: true }
      const failure = failures.shift()
      if (failure) throw new Error(failure)
      return { ...base, revision: 'c'.repeat(24), seconds: 10, rows: [] }
    })
    const told = await channel.submit({ ...base, rows: [] }, { op: 'interval', seconds: 10 }, async () => {})
      .then(({ result }) => result, (error: Error) => error.message)
    return [told, ...asked]
  }
  assert.deepEqual(await after('busy', 'rejected'), ['saved', 'interval', 'read', 'read', 'read'])
  assert.deepEqual(await after('rejected', 'rejected', 'rejected'), ['unconfirmed', 'interval', 'read', 'read', 'read'])
})

test('a refused change is not followed by a reading', async () => {
  const asked: unknown[] = []
  const channel = countdownChannel({ epoch: 1, back: false }, async (_, __, { op }) => {
    asked.push(op)
    throw new Error('rejected')
  })
  await assert.rejects(channel.submit({ ...base, rows: [] }, { op: 'interval', seconds: 10 }, async () => {}), { message: 'rejected' })
  assert.deepEqual(asked, ['interval'])
})

test('a change ends with its session, and a next one with the same number does not finish it', async () => {
  const keys: Keys = { epoch: 1, back: false }
  const sent: unknown[] = []
  const channel = countdownChannel(keys, async (_, epoch, { op }) => {
    sent.push([epoch, op])
    // As `cardRequest` does with the number of the session that is there now.
    if (epoch !== 1) throw new Error('unavailable')
    return op === 'read' ? { ...base, rows: [] } : { requested: true }
  })
  let heard: unknown = 'nothing'
  let on: () => void = () => {}
  void channel.submit({ ...base, rows: [] }, { op: 'interval', seconds: 10 }, () => new Promise(done => { on = done }))
    .then(value => { heard = value }, (error: unknown) => { heard = error })
  await new Promise(setImmediate)
  assert.deepEqual(sent, [[1, 'interval'], [1, 'read']], 'it waits before it reads again')
  keys.over = true
  on()
  await new Promise(setImmediate)
  assert.deepEqual(sent.slice(2), [[NaN, 'read']], 'which no session accepts')
  assert.equal(heard, 'nothing')
})
