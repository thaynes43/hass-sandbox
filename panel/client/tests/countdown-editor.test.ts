import assert from 'node:assert/strict'
import test from 'node:test'
import { changed, cleanDraft, countdownChannel, newDraft, observed, previewText, validDraft } from '../src/core/countdown-editor.ts'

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
  const channel = countdownChannel(1, () => 1, async (_, __, body) => {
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

test('a person may write anything, and only oversized text and control characters are refused', () => {
  const { draft } = countdown('Sky '.repeat(258) + '\n\t' + 'Wind '.repeat(352) + '🌞')
  assert.ok(validDraft(draft))
  for (const words of ['Party at 7 p.m.', 'Trip, e.g. beach', 'https://example.invalid', 'Mom & Dad <3', '👨‍👩‍👧 reunion', 'x'.repeat(255)]) {
    assert.ok(validDraft({ ...draft, title: words, subtitle: words, prompt: draft.prompt + words }), words)
  }
  for (const words of ['\r', '\u0000', '\ud800', '\u202e', 'x'.repeat(256)]) {
    assert.ok(!validDraft({ ...draft, title: 'Picnic' + words }))
    assert.ok(!validDraft({ ...draft, subtitle: words }))
    if (words.length === 1) assert.ok(!validDraft({ ...draft, prompt: draft.prompt + words }))
  }
  assert.ok(!validDraft({ ...draft, title: 'two\nlines' }))
  assert.ok(!validDraft({ ...draft, prompt: prompt + '!' }))
})

test('a saved row without a date opens, and only saving it needs one', async () => {
  const saved = countdown('Meadow')
  const read = (draft: object) => countdownChannel(1, () => 1, async () => ({ ...base, rows: [{ ...saved, draft: { ...saved.draft, ...draft } }] })).read()
  const [row] = (await read({ target: '' })).rows
  assert.equal(row.draft.target, '')
  assert.ok(!validDraft(row.draft))
  assert.ok(validDraft({ ...row.draft, target: '2028-02-29T12:00' }))
  for (const draft of [{ target: 'soon' }, { target: '2027-02-29T12:00' }, { style: {} }, { title: 1 }]) {
    await assert.rejects(read(draft), /unavailable/)
  }
})

test('a locked row says why, stays read-only and cannot confirm an edit to empty text', async () => {
  const locked = { ...countdown(''), locked: 'Too long to edit here' }
  const other = { ...countdown(prompt), key: 'd'.repeat(24) }
  const channel = countdownChannel(1, () => 1, async () => ({ ...base, rows: [locked, other] }))
  const after = await channel.read()
  assert.deepEqual(after.rows.map(row => row.locked), ['Too long to edit here', undefined])
  const before = { ...base, revision: 'c'.repeat(24), rows: [countdown('Earlier'), other] }
  assert.equal(observed(before, after, { op: 'edit', key: locked.key, draft: locked.draft }), undefined)
})
