import assert from 'node:assert/strict'
import test from 'node:test'
import { changed, cleanDraft, countdownChannel, newDraft, observed, validDraft } from '../src/core/countdown-editor.ts'

function countdown(prompt: string) {
  return {
    key: 'a'.repeat(24), remaining: 'NOW', generating: false, expired: false, art: null,
    draft: { ...newDraft(), title: 'Picnic', target: '2028-02-29T12:00', prompt },
  }
}

const base = { revision: 'b'.repeat(24), seconds: 30, canAdd: true }
const prompt = ' ' + 'Sky '.repeat(1023) + '🌞\n'

test('read and edit preserve all 4096 prompt units, including line breaks and outer spaces', async () => {
  assert.equal(prompt.length, 4096)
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

test('the editor rejects oversized text, control characters and links on long lines', () => {
  const draft = countdown('Sky '.repeat(258) + '\n' + 'Wind '.repeat(352) + '🌞').draft
  assert.ok(validDraft(draft))
  for (const suffix of ['https://example.invalid', 'sensor.sample', '<tag>', '\r', '\u0000', '\ud800']) {
    assert.ok(!validDraft({ ...draft, prompt: draft.prompt + suffix }))
  }
  assert.ok(!validDraft({ ...draft, prompt: prompt + '!' }))
})

test('a withheld prompt keeps its row read-only and cannot confirm an edit to empty text', async () => {
  const locked = { ...countdown(''), promptTooLong: true }
  const other = { ...countdown(prompt), key: 'd'.repeat(24) }
  const channel = countdownChannel(1, () => 1, async () => ({ ...base, rows: [locked, other] }))
  const after = await channel.read()
  assert.ok(after.rows[0].promptTooLong)
  assert.ok(!after.rows[1].promptTooLong)
  const before = { ...base, revision: 'c'.repeat(24), rows: [countdown('Earlier'), other] }
  assert.equal(observed(before, after, { op: 'edit', key: locked.key, draft: locked.draft }), undefined)
})
