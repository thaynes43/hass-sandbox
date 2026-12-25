import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  ago, daysLeft, failure, listMark, movieRequests, showDay, titleOf, type MovieExtra, type MovieLists, type Send,
} from '../src/core/movie-actions.ts'
import type { MovieRow } from '../src/core/movie-view.ts'

// Every value below is made up for the test. Nothing here is household data.

const row = (title: string, patch: Partial<MovieRow> = {}): MovieRow => ({ category: 'in_theaters', title, year: '2031', runtime: '', ...patch })
const lists: MovieLists = {
  titles: [
    { key: 'a', category: 'in_theaters', title: 'Harbor', year: '1990', liked: false },
    { key: 'b', category: 'in_theaters', title: 'Harbor', year: '2031', liked: true },
    { key: 'c', category: 'plex_movies', title: 'Harbor', year: '2031', liked: false },
  ],
  hidden: [], updated: null, actions: [],
}
const extra = (days: string[]): MovieExtra => ({ key: 'b', facts: { lines: ['Dir. A. Sample'] }, showtimes: { note: '', days: days.map(date => ({ date, theaters: [] })) } })
const noPause = () => Promise.resolve()

/** Requests held open until the test answers them, in the order they were sent. */
function wire() {
  const sent: { body: Record<string, unknown>; epoch: number; name: string; answer: (value: unknown) => void; fail: (code: string) => void }[] = []
  const send: Send = <T>(name: string, epoch: number, body: Record<string, unknown>) => new Promise<T>((resolve, reject) => {
    sent.push({ name, epoch, body, answer: value => resolve(value as T), fail: code => reject(new Error(code)) })
  })
  return { sent, send }
}
const settle = () => new Promise(resolve => setImmediate(resolve))

test('a key belongs to one category, title and year', () => {
  assert.equal(titleOf(lists, row('Harbor'))?.key, 'b')
  assert.equal(titleOf(lists, row('Harbor', { year: '1990' }))?.key, 'a')
  assert.equal(titleOf(lists, row('Harbor', { category: 'plex_movies' }))?.key, 'c')
  assert.equal(titleOf(lists, row('Harbor', { year: '' })), undefined)
  assert.equal(titleOf(null, row('Harbor')), undefined)
  assert.equal(titleOf(lists, null), undefined)
})

test('only a change to the titles or their order reads the lists again', () => {
  const rows = [row('Harbor'), row('Tide')]
  assert.equal(listMark(rows), listMark([row('Harbor', { runtime: '118' }), row('Tide')]))
  assert.notEqual(listMark(rows), listMark([rows[1], rows[0]]))
  assert.notEqual(listMark([]), listMark(undefined))
})

test('days are named from the display clock and past ones are dropped', () => {
  const late = new Date(2031, 0, 10, 23, 59).getTime()
  assert.equal(showDay('2031-01-10', late), 'Today · Fri, Jan 10')
  assert.equal(showDay('2031-01-11', late), 'Tomorrow · Sat, Jan 11')
  assert.equal(showDay('2031-01-12', late), 'Sun, Jan 12')
  assert.equal(showDay('2031-01-11', late + 120_000), 'Today · Sat, Jan 11')
  assert.deepEqual(daysLeft(extra(['2031-01-10', '2031-01-11']), late + 120_000).map(({ date }) => date), ['2031-01-11'])
  assert.deepEqual(daysLeft(null, late), [])
})

test('the age of the lists is plain and never negative', () => {
  assert.equal(ago(null, 1e12), '')
  for (const [seconds, said] of [[-30, 'just now'], [59, 'just now'], [60, '1 min ago'], [3600, '1 hr ago'], [172_800, '2 days ago']] as const) {
    assert.equal(ago(1000, (1000 + seconds) * 1000), `Updated ${said}`)
  }
})

test('only an unknown outcome says the write may have happened', () => {
  for (const code of ['conflict', 'busy', 'unavailable', 'rejected']) assert.doesNotMatch(failure(new Error(code), 'dismiss'), /Not confirmed/)
  for (const error of [new Error('unconfirmed'), new TypeError('x'), null]) assert.match(failure(error, 'dismiss'), /^Not confirmed/)
  assert.notEqual(failure(new Error('busy'), 'refresh'), failure(new Error('busy'), 'like'))
})

test('requests go one at a time under the first epoch, and a failure does not block the next', async () => {
  const { sent, send } = wire()
  const requests = movieRequests(send, 7, noPause)
  const like = requests.write({ op: 'like', key: 'b', on: false })
  const read = requests.read()
  await settle()
  assert.deepEqual(sent.map(({ name, epoch, body }) => [name, epoch, body]), [['movie', 7, { op: 'like', key: 'b', on: false }]])
  sent[0].fail('unconfirmed')
  await assert.rejects(like, /unconfirmed/)
  await settle()
  assert.deepEqual(sent[1].body, { op: 'read' })
  sent[1].answer(lists)
  assert.equal(await read, lists)
  assert.equal(sent.length, 2)
})

test('a title already left is not looked up', async () => {
  const { sent, send } = wire()
  const requests = movieRequests(send, 7, noPause)
  let open = 'a'
  const first = requests.detail('a', () => open === 'a')
  const second = requests.detail('b', () => open === 'b')
  const third = requests.detail('c', () => open === 'c')
  await settle()
  open = 'c'
  sent[0].answer(null)
  await first
  assert.equal(await second, undefined)
  await settle()
  assert.deepEqual(sent.map(({ body }) => body.key), ['a', 'c'])
  sent[1].answer(null)
  await third
})

test('a busy read is asked for once more; a busy write is not', async () => {
  const { sent, send } = wire()
  let pauses = 0
  const requests = movieRequests(send, 7, () => { pauses += 1; return Promise.resolve() })
  const read = requests.read()
  await settle()
  sent[0].fail('busy')
  await settle()
  sent[1].fail('busy')
  await assert.rejects(read, /busy/)
  const write = requests.write({ op: 'refresh' })
  await settle()
  sent[2].fail('busy')
  await assert.rejects(write, /busy/)
  assert.deepEqual([sent.length, pauses], [3, 1])
})

test('no read that waits is sent after the sheet closes', async () => {
  const { sent, send } = wire()
  const requests = movieRequests(send, 7, noPause)
  const read = requests.read()
  const detail = requests.detail('a', () => true)
  await settle()
  requests.close()
  sent[0].answer(lists)
  await read
  assert.equal(await detail, undefined)
  assert.equal(sent.length, 1)
})

test('a write waits for no details, and older lists that come after its own are not shown', async () => {
  const { sent, send } = wire()
  const requests = movieRequests(send, 7, noPause)
  void requests.detail('a', () => true)
  await settle()
  const write = requests.write({ op: 'dismiss', key: 'a' })
  assert.deepEqual(sent.map(({ body }) => body.op), ['detail', 'dismiss'])
  requests.close()
  const newer = { ...lists }
  sent[1].answer(newer)
  assert.equal(await write, newer, 'also when its sheet has been closed')

  const other = movieRequests(send, 7, noPause)
  const read = other.read()
  await settle()
  const like = other.write({ op: 'like', key: 'a', on: true })
  sent[3].answer(newer)
  await like
  await settle()
  sent[2].answer(lists)
  assert.equal(await read, undefined)
  const again = other.read()
  await settle()
  sent[4].answer(newer)
  assert.equal(await again, newer)
})
