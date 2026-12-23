import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { moviePosters, posterQueue } from '../src/core/movie-posters.ts'

beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'], now: 1_000_000 }))
afterEach(() => mock.timers.reset())
const settle = () => new Promise(resolve => setImmediate(resolve))

function shelf() {
  const queue = posterQueue(Date.now)
  const starts: string[] = []
  const releases: ((loaded: boolean) => void)[] = []
  function request(path: string, selected = false) {
    const owner = new globalThis.AbortController()
    queue(path, owner.signal, () => new Promise<boolean>(resolve => {
      starts.push(path)
      releases.push(resolve)
    }), selected)
    return owner
  }
  const owners = Array.from({ length: 14 }, (_, index) => request(String(index)))
  return { request, starts, releases, owners }
}

test('two full visible rails never start more than eight concurrent posters even after refill', async () => {
  const { starts, releases } = shelf()
  assert.deepEqual(starts, ['0', '1', '2', '3', '4', '5', '6', '7'])
  mock.timers.tick(10_000)
  assert.equal(starts.length, 8)
  releases[0](true)
  await settle()
  assert.deepEqual(starts.slice(8), ['8'])
  releases[1](false)
  await settle()
  assert.deepEqual(starts.slice(8), ['8', '9'])
})

test('only still-visible posters consume the next gateway credits, and leaving cancels the wait', async () => {
  const { starts, releases, owners } = shelf()
  for (const done of releases) done(true)
  await settle()
  owners[8].abort()
  mock.timers.tick(999)
  assert.equal(starts.length, 8)
  mock.timers.tick(1)
  assert.deepEqual(starts.slice(8), ['9'])
  for (const owner of owners) owner.abort()
  mock.timers.tick(15_000)
  assert.equal(starts.length, 9)
})

test('Back can revisit successful revisions while cold requests and failed revisions wait', async () => {
  const { starts, releases, owners, request } = shelf()
  owners.slice(8).forEach(owner => owner.abort())
  releases[0](false)
  releases[1](true)
  await settle()
  request('0')
  request('1')
  assert.deepEqual(starts.slice(8), ['1'])
  mock.timers.tick(1000)
  assert.deepEqual(starts.slice(8), ['1', '0'])
})

test('reopening the sheet retains spent credits even after its first requests were canceled', async () => {
  const starts: string[] = []
  const first = new globalThis.AbortController()
  for (let at = 0; at < 8; at++) {
    moviePosters(`old-${at}`, first.signal, async () => { starts.push(`old-${at}`); return false })
  }
  first.abort()
  await settle()
  assert.equal(starts.length, 8)
  const reopened = (await import('../src/core/movie-posters.ts')).moviePosters
  const next = new globalThis.AbortController()
  try {
    reopened('new', next.signal, async () => { starts.push('new'); return false })
    await settle()
    assert.equal(starts.length, 8, 'a new sheet does not grant another cold burst')
  } finally {
    next.abort()
  }
})

test('a selected poster gets the next credit ahead of cold shelf requests', async () => {
  const { starts, releases, request } = shelf()
  request('selected', true)
  request('abandoned', true).abort()
  for (const done of releases) done(true)
  await settle()
  mock.timers.tick(999)
  assert.equal(starts.length, 8)
  mock.timers.tick(1)
  assert.deepEqual(starts.slice(8), ['selected'])
  mock.timers.tick(1000)
  assert.deepEqual(starts.slice(8), ['selected', '8'])
})
