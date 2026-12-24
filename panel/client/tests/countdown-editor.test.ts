import assert from 'node:assert/strict'
import test from 'node:test'
import {
  changed, cleanDraft, countdownChannel, followed, made, newDraft, observed, previewText, validDraft, type Change, type EditorRow, type Settings,
} from '../src/core/countdown-editor.ts'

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
  const [row] = (await countdownChannel(1, () => 1, async () => ({ ...base, rows: [{ ...saved, draft: { ...saved.draft, target: '' } }] })).read()).rows
  assert.equal(row.draft.target, '')
  assert.ok(!validDraft(row.draft))
  assert.ok(validDraft({ ...row.draft, target: '2028-02-29T12:00' }))
  for (const target of ['soon', '2027-02-29T12:00', '12028-02-29T12:00']) assert.ok(!validDraft({ ...row.draft, target }))
})

test('a locked row says why, cannot confirm an edit to empty text, and its deletion is confirmed as any other', async () => {
  const locked = { ...countdown(''), locked: 'Too long to edit here' }
  const other = { ...countdown(prompt), key: 'd'.repeat(24) }
  const channel = countdownChannel(1, () => 1, async () => ({ ...base, rows: [locked, other] }))
  const after = await channel.read()
  assert.deepEqual(after.rows.map(row => row.locked), ['Too long to edit here', undefined])
  const before = { ...base, revision: 'c'.repeat(24), rows: [countdown('Earlier'), other] }
  assert.equal(observed(before, after, { op: 'edit', key: locked.key, draft: locked.draft }), undefined)
  const gone = { ...after, revision: 'e'.repeat(24), rows: [other] }
  assert.equal(observed(after, gone, { op: 'delete', key: locked.key, confirm: true }), 'saved')
  assert.equal(observed(after, { ...gone, rows: [locked, other] }, { op: 'delete', key: locked.key, confirm: true }), undefined)
})

const edited = (row: EditorRow, part: Partial<EditorRow['draft']>): EditorRow => ({ ...row, draft: { ...row.draft, ...part } })
const some = (n: number): EditorRow => ({ key: String(n).repeat(24), remaining: '', expired: false, generating: false, art: null, draft: { ...newDraft(), title: `Trip ${n}`, target: '2031-06-12T18:15' } })
/** The same rows from a gateway that has started again: every key is another one. */
const restarted = (rows: EditorRow[]) => rows.map(row => ({ ...row, key: row.key.replaceAll(/./g, digit => String(9 - Number(digit))) }))

test('a row is found again after the gateway has started again, by its words, and only while nobody has changed it', () => {
  const [one, two] = [some(1), some(2)]
  assert.equal(followed(one, [two, one])?.key, one.key)
  const next = restarted([one, two])
  assert.equal(followed(one, next)?.key, next[0].key)
  assert.equal(followed(one, [edited(one, { title: 'Changed' }), two]), undefined)
  assert.equal(followed(one, restarted([edited(one, { title: 'Changed' }), two])), undefined)
  assert.equal(followed(one, [two]), undefined, 'removed')
  assert.equal(followed(one, [{ ...one, locked: 'Cannot be shown here' }]), undefined)
  // Two rows with the same words cannot be told apart once their keys are others.
  const twin = { ...one, key: '3'.repeat(24) }
  assert.equal(followed(one, [twin, one])?.key, one.key)
  assert.equal(followed(one, restarted([twin, one])), undefined)
  // The key stands for a row whose words are others now, so the one with the same words is not it.
  assert.equal(followed(one, [edited(one, { title: 'Changed' }), twin]), undefined)
})

test('after a lost link the next reading tells whether a change was made', () => {
  const rows = [some(1), some(2)]
  const at = (rows: EditorRow[], seconds = 30): Settings => ({ revision: 'a'.repeat(24), seconds, canAdd: true, rows })
  const draft = { ...rows[0].draft, title: 'Longer trip' }
  const [edit, add, remove, interval, generate]: Change[] = [
    { op: 'edit', key: rows[0].key, draft }, { op: 'add', draft, generate: false }, { op: 'delete', key: rows[0].key, confirm: true },
    { op: 'interval', seconds: 45 }, { op: 'generate', key: rows[0].key, prompt: 'A lake' },
  ]
  for (const as of [(rows: EditorRow[]) => rows, restarted]) {
    const after: [Change, Settings][] = [
      [edit, at(as([edited(rows[0], { title: 'Longer trip' }), rows[1]]))], [add, at(as([...rows, { ...some(3), draft }]))],
      [remove, at(as([rows[1]]))], [interval, at(as(rows), 45)],
    ]
    for (const [change, next] of after) {
      assert.ok(made(at(rows), next, change), change.op)
      assert.ok(!made(at(rows), at(as(rows)), change), `${change.op}: nothing has changed`)
    }
    // Somebody else's change is not taken for it.
    assert.ok(!made(at(rows), at(as([rows[0]])), remove), 'another row was removed')
    assert.ok(!made(at(rows), at(as([edited(rows[0], { title: 'Not that' }), rows[1]])), edit))
    assert.ok(!made(at(rows), at(as([edited(rows[0], { title: 'Not that' }), rows[1]])), remove), 'it was edited, not removed')
    // An image takes minutes. The row itself says that it is being made.
    assert.ok(!made(at(rows), at(as([{ ...rows[0], generating: true }, rows[1]])), generate))
  }
})
