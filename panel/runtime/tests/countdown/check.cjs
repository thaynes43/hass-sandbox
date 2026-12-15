// Two isolated touch clients and one disposable store. All traffic is in memory or stdin.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { script } = require('../test-bundle.cjs')

async function check(browser, bundle, transact) {
  const faults = []
  const results = []
  async function open() {
    const page = await browser.newPage({ viewport: { width: 1920, height: 1080 }, hasTouch: true, offline: true })
    page.setDefaultTimeout(5000)
    page.on('request', () => faults.push('network request'))
    page.on('websocket', () => faults.push('socket'))
    page.on('pageerror', error => faults.push(error.message))
    await page.exposeFunction('exchange', async edit => {
      const reply = await transact(edit)
      results.push(reply.result)
      return reply
    })
    await page.evaluate(model => { window.initial = model }, (await transact(null)).model)
    await page.addStyleTag({ content: 'body { margin: 0; }' + bundle.css })
    await page.addScriptTag({ content: bundle.js })
    const id = name => page.getByTestId(name)
    await id('new').waitFor()
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    return {
      page, id, tap: name => id(name).tap(),
      revision: rev => page.waitForFunction(value => window.shownRevision() === value, rev),
    }
  }

  const a = await open()
  await a.tap('new')
  assert.ok(await a.id('save').isDisabled())
  await a.id('title').fill('  Camp  ')
  await a.id('subtitle').fill('First evening')
  await a.id('target').fill('2031-06-12T18:15')
  await a.tap('save')
  await a.revision(1)
  const [row] = (await transact(null)).model.countdowns
  assert.equal(row.title, 'Camp')
  assert.equal(row.subtitle, 'First evening')
  assert.equal(row.target_datetime, '2031-06-12T18:15')
  const edit = 'edit-' + row.id
  const remove = 'delete-' + row.id
  const b = await open()
  await b.tap(edit)
  assert.equal(await b.id('target').inputValue(), row.target_datetime)
  await b.id('title').fill('Stale draft')
  await a.tap(edit)
  await a.id('title').fill('Summer camp')
  await a.tap('save')
  await a.revision(2)
  await b.tap('save')
  await b.revision(2)
  assert.deepEqual(results, ['saved', 'saved', 'conflict'])
  assert.equal((await transact(null)).model.countdowns[0].title, 'Summer camp')
  await b.id('stale').waitFor()
  assert.equal(await b.id('title').inputValue(), 'Stale draft')
  assert.ok(await b.id('save').isDisabled())
  await b.tap('cancel')
  await b.tap(remove)
  await b.id('confirm-delete').waitFor()

  await a.id('rotation').fill('42')
  await a.tap('apply-rotation')
  await a.revision(3)
  // A model refresh while the confirmation is open invalidates that intent.
  await b.page.evaluate(model => window.refreshModel(model), (await transact(null)).model)
  await b.id('stale').waitFor()
  assert.ok(await b.id('confirm-delete').isDisabled())
  await b.tap('cancel')
  await b.page.close()
  await a.page.close()
  const fresh = await open()
  assert.equal(await fresh.id('rotation').inputValue(), '42')
  await fresh.tap(remove)
  await fresh.id('confirm-delete').waitFor()
  assert.equal((await transact(null)).model.revision, 3)
  await fresh.tap('confirm-delete')
  await fresh.revision(4)
  await fresh.id(edit).waitFor({ state: 'detached' })
  assert.deepEqual((await transact(null)).model, {
    revision: 4, active_index: 0, rotation_interval_s: 42, countdowns: [],
  })
  assert.deepEqual(results, ['saved', 'saved', 'conflict', 'saved', 'saved'])
  assert.deepEqual(faults, [])
  console.log('Countdown edits, stale draft, reopen, rotation and delete matched the checked-in publisher offline')
}

async function run() {
  const bundle = await script('countdown/driver.svelte.ts')
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const peer = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/countdown/peer.py'], {
    env: { PYTHONPATH: 'panel/gateway:panel/features/countdown', PATH: process.env.PATH },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exit = once(peer, 'exit')
  try {
    const stream = createInterface({ input: peer.stdout })[Symbol.asyncIterator]()
    await check(browser, bundle, async edit => {
      peer.stdin.write(JSON.stringify(edit) + '\n')
      const { value, done } = await stream.next()
      assert.ok(!done, 'countdown peer closed')
      return JSON.parse(value)
    })
  } finally {
    peer.stdin.end()
    await browser.close()
    assert.equal((await exit)[0], 0)
  }
}

run().catch(error => { console.error(error); process.exitCode = 1 })
