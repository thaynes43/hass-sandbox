import assert from 'node:assert/strict'
import { afterEach, beforeEach, mock, test } from 'node:test'
import { posterStore, type Print } from '../src/core/posters.ts'

// What a display does while Home Assistant answers its socket but not for pictures, as when it starts.
// The store is the real one. The gateway is a model of ArtFrame: three reads at once, five seconds for
// each, and two seconds before a picture that failed is read again. test_art_frame.py checks those rules.
beforeEach(() => mock.timers.enable({ apis: ['setTimeout', 'Date'] }))
afterEach(() => mock.timers.reset())
const settle = () => new Promise(resolve => setImmediate(resolve))
const sleep = (ms: number) => new Promise(resolve => setTimeout(resolve, ms))

type Fault = 'hangs' | 'refuses'

function display(fault: Fault, wanted: number, alone: boolean) {
  const failed = new Map<string, number>()
  const reads: number[] = []
  let up = false, free = 3
  async function answer(revision: string): Promise<Print> {
    // A picture that could not be read is a 503. As a 404, "there is none", it was asked for every five minutes.
    if (Date.now() < (failed.get(revision) ?? 0)) throw new Error('503')
    while (!free) await sleep(100)
    free--
    try {
      reads.push(Date.now())
      if (up) return { src: 'blob:' + revision }
      if (fault === 'hangs') await sleep(5000)
    } finally { free++ }
    failed.set(revision, Date.now() + 2000)
    throw new Error('503')
  }
  const store = posterStore((revision, signal) => Promise.race([
    answer(revision), new Promise<never>((_, reject) => signal.addEventListener('abort', () => reject(new Error('late')))),
  ]), () => {}, alone ? 8 : 60, alone)
  const revisions = Array.from({ length: wanted }, (_, at) => `p${at}`)
  store.want({}, revisions)
  return {
    reads,
    recover: () => { up = true },
    whole: () => revisions.every(each => store.held.get().get(each)?.src),
  }
}

async function run(ms: number, until = () => false): Promise<number> {
  for (let at = 0; at < ms; at += 250) {
    if (until()) return at
    mock.timers.tick(250)
    for (let turn = 0; turn < 3; turn++) await settle()
  }
  return ms
}

/** The longest wait for all pictures after an outage, and the most reads in ten seconds of it. */
async function outage(fault: Fault, wanted: number, alone: boolean) {
  let wait = 0, most = 0
  // It ends at any point of the store's own rhythm.
  for (let lasts = 90_000; lasts < 106_000; lasts += 1000) {
    const { reads, recover, whole } = display(fault, wanted, alone)
    await run(lasts)
    for (const from of reads) most = Math.max(most, reads.filter(at => at >= from && at < from + 10_000).length)
    recover()
    wait = Math.max(wait, await run(400_000, whole))
  }
  return { wait: wait / 1000, most }
}

for (const [name, wanted, alone] of [['the film posters', 40, false], ['the pictures of a carousel', 6, true]] as const) {
  test(`${name} are back soon after Home Assistant is, and ask little until then`, async () => {
    const refused = await outage('refuses', wanted, alone)
    const hung = await outage('hangs', wanted, alone)
    assert.ok(refused.wait <= 11, `${refused.wait} s after refusals`)
    // A read that began just before may still take its five seconds.
    assert.ok(hung.wait <= 16, `${hung.wait} s after silence`)
    assert.ok(refused.most <= (alone ? 2 * wanted : 8) && hung.most <= 8, `${refused.most} and ${hung.most} reads in ten seconds`)
  })
}
