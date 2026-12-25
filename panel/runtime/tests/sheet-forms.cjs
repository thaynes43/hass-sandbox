// Production client -> HTTPS/LAN runtime -> gateway -> simulated HA WebSocket.
// Whatever someone types in a form on a sheet must outlast the gateway: a rollout restarts it under every open sheet.
// Three forms keep it the same way, so they go through the same scenes at the same time, each on a wall of its own. The
// Board has a part for its drawing at the end. The answers of the gateway to them are played here. All data is made up.
const assert = require('node:assert/strict')
const { spawn } = require('node:child_process')
const { once } = require('node:events')
const { createInterface } = require('node:readline')
const { chromium } = require('playwright')
const { movingClock } = require('./page-clock.cjs')
const countdownForm = require('../../client/tests/countdown/form.json')

const hex = (value, length = 24) => String(value).repeat(length).slice(0, length)
const month = new Date().toLocaleDateString('en-CA', { timeZone: 'America/New_York' }).slice(0, 7)
const SCHOOLS = ['West', 'Selected school 1', 'East']

/** What the house has saved. A change counts up for its form, whose next reading then has another revision. */
let house, photoForm
const reset = () => { house = { title: 'Day trip', added: [], schools: SCHOOLS.slice(0, 2), filter: 'Beach', seconds: 30, every: 30, after: 600, fetches: 0, changes: Object.fromEntries(['countdown', 'lunch', 'photos'].map(name => [name, (house?.changes[name] ?? 0) + 1])) } }
reset()

/**
 * The forms: how to get to one, what to type, what it then holds, what one save changes, and what the sheet says.
 * `answer` is the gateway's. One that has started again names its revisions anew, except for photos, so it takes the
 * `link`. A row keeps its key.
 */
const forms = {
  countdown: {
    group: 'timers', read: ['read'], op: 'edit',
    // Whether a change is in the rows, the gateway says at once, or with the first reading after a lost link.
    answer: (body, link) => ({ ...countdownForm, ...forms.countdown.found(body.sent ?? body), revision: hex(`${link}${house.changes.countdown}`), seconds: house.seconds, canAdd: true, rows: [
      { key: hex('a'), remaining: '160D 2H 3M', expired: false, generating: false, art: null, draft: {
        title: house.title, subtitle: '', target: `${Number(month.slice(0, 4)) + 1}-06-02T09:15`, prompt: '',
        style: { size: 50, titleSize: 24, position: 70, titlePosition: 8, color: '#ffd24a', shadow: true },
      } },
      ...house.added.map((draft, at) => ({ key: hex(at + 1), remaining: '9D 1H 2M', expired: false, generating: false, art: null, draft })),
    ] }),
    found: ({ op, draft, rows }) => (op === 'edit' ? draft.title === house.title : op === 'add' && (!rows || house.added.length === rows.length)) && { said: 'Countdown saved.' },
    fits: (body, link) => body.revision === hex(`${link}${house.changes.countdown}`) && (body.op === 'add' || body.key === hex('a')),
    save: body => { if (body.op === 'add') house.added.push(body.draft); else house.title = body.draft.title },
    other: () => { house.title = 'Road trip' },
    async open({ id }) {
      if (!await id('countdown-editor').count()) await id('countdown-manage').and(id('detail').locator(':enabled')).tap()
      await id('countdown-edit').first().tap()
    },
    form: ({ id }) => id('countdown-editor'),
    key: ({ id }) => id('countdown-save'),
    type: (wall, stage) => forms.countdown.form(wall).getByLabel('Title', { exact: true }).fill(stage === 1 ? 'Half a' : 'Half a title'),
    holds: wall => forms.countdown.form(wall).getByLabel('Title', { exact: true }).inputValue(),
    typed: ['Half a', 'Half a title'],
    reload: 'Discard and reload',
    made: 'Countdown saved.',
    unsure: 'Change not confirmed. Check it, then try again.',
    no: 'Change refused. Check the text and settings.',
    taken: 'Another change arrived. Reload before editing again.',
  },
  lunch: {
    group: 'lunch', read: ['read', 'settings', 'waiting'], op: 'save',
    answer: (body, link) => ({ revision: hex(`${link}${house.changes.lunch}`, 32), months: [{ title: 'North', month, previous: true, next: false }],
      ...(body.op !== 'read' && { choices: SCHOOLS.map(title => ({ title, selected: house.schools.includes(title) })) }) }),
    fits: (body, link) => body.revision === hex(`${link}${house.changes.lunch}`, 32),
    save: body => { house.schools = body.indices.map(index => SCHOOLS[index]) },
    other: () => { house.schools = ['West'] },
    open: ({ id }) => id('detail').locator('[data-testid^="lunch-settings-"]:enabled').tap(),
    form: ({ id }) => id('detail').locator('.lunch-settings'),
    key: ({ id }) => id('detail').locator('[data-testid^="lunch-save-"]'),
    type: (wall, stage) => forms.lunch.form(wall).getByRole('checkbox', { name: SCHOOLS[stage === 1 ? 2 : 1] }).tap(),
    holds: wall => forms.lunch.form(wall).locator('label').evaluateAll(labels => labels.filter(label => label.querySelector('input').checked).map(label => label.textContent.trim()).join()),
    typed: [SCHOOLS.join(), 'West,East'],
    reload: 'Settings',
    made: 'Schools saved.',
    unsure: 'Could not confirm your school selection.',
    taken: 'The school list changed. Tap Settings to see the latest selection.',
  },
  photos: {
    group: 'photos', read: [undefined, 'check'], op: 'save',
    answer: ({ op, revision, config }) => ({
      ...(op === 'check' && revision !== hex(house.changes.photos, 64) && { draft: config.filters[0].name === house.filter ? 'made' : 'taken' }),
      revision: hex(house.changes.photos, 64), status: 'idle', active: 0, empty: [], viewer: { paused: false, interval: house.every, resume: house.after },
      form: photoForm, people: ['Bea', 'Cy'], albums: [], fetched: { at: null, text: '' },
      config: {
        filters: [{ name: house.filter, selection: 'all_photos', recurring_date_ranges: [{ start: '12-20', end: '01-05' }], rating: 4 }], num_photos: 10, update_interval_minutes: 60, download_quality: 'original',
        location_aliases: { Cabin: { city: 'Example Town' }, Lake: { country: 'Example Land' } }, favorite_people: [], people_cutoff: 5, show_favorite_people_only: false,
      },
    }),
    fits: body => 'seconds' in body || body.revision === hex(house.changes.photos, 64),
    save: body => {
      if (body.op === 'fetch') house.fetches += 1
      else if ('seconds' in body) house[body.op === 'interval' ? 'every' : 'after'] = body.seconds
      else house.filter = body.config.filters[0].name
    },
    other: () => { house.filter = 'Mountains' },
    async open({ id }) { if (await id('photo-edit-0').count()) await id('photo-edit-0').tap() },
    form: ({ id }) => id('photo-settings'),
    key: ({ id }) => id('photo-settings').getByRole('button', { name: 'Save changes' }),
    type: (wall, stage) => forms.photos.form(wall).getByLabel('Filter name', { exact: true }).fill(stage === 1 ? 'Half a' : 'Half a name'),
    holds: wall => forms.photos.form(wall).getByLabel('Filter name', { exact: true }).inputValue(),
    typed: ['Half a', 'Half a name'],
    reload: 'Reload', discard: 'Discard',
    made: /Saved/,
    unsure: 'Unsaved changes',
    taken: 'Settings changed elsewhere. Reload before saving.',
  },
}

/** The Board has more than one draft. Only what it shares with the others is looked at here, sheet-return.cjs has the rest. */
const board = {
  group: 'board', read: ['read', 'ideas'],
  answer: () => ({
    board: { rev: hex('a'), source: 'clock', frame: ' '.repeat(132), sleeping: false, manual: false },
    library: { message: 0, art: 0 }, creators: ['Ada', 'Guest'], ai: { off: 'Synthetic: no AI here.' }, grants: ['send', 'library'], autos: [],
  }),
  key: ({ id }) => id('board-compose').getByRole('button', { name: 'Send to board' }),
  /** How many flaps have a color. */
  holds: ({ id }) => id('board-draw').locator('[data-color]').count(),
}

async function run() {
  const proc = spawn(process.env.TEST_PYTHON || 'panel/gateway/.venv/bin/python', ['panel/runtime/tests/browser_server.py'], {
    env: {
      PATH: process.env.PATH, HOME: process.env.HOME, PYTHONPATH: '.:panel/gateway', PANEL_ADMISSION: 'lan',
      PANEL_TEST_CONTROLS: '1', PANEL_TEST_WEEK: '1', PANEL_TEST_CAMERAS: '1', PANEL_CAMERA_STILLS: '1',
      ...(process.env.PANEL_TEST_DIST_DIR && { PANEL_TEST_DIST_DIR: process.env.PANEL_TEST_DIST_DIR }),
    },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  const exited = once(proc, 'exit')
  const lines = createInterface({ input: proc.stdout })[Symbol.asyncIterator]()
  const read = async () => JSON.parse((await lines.next()).value)
  const send = command => { proc.stdin.write(command + '\n'); return read() }
  const { origin, controls } = await read()
  photoForm = controls.photoForm
  const browser = await chromium.launch({ args: ['--disable-background-networking', '--mute-audio'] })
  const walls = []
  const each = act => Promise.all(walls.map(act))
  /** Waits for something that no element shows. */
  async function until(what, is) {
    for (let n = 0; n < 150; n++) {
      if (await is()) return
      await walls[0].page.waitForTimeout(100)
    }
    assert.fail('never: ' + what)
  }
  try {
    /** A wall of its own, for one form. Several can be hung at the same time, so each is told its place. */
    async function hang(name, form, prepare = () => {}, at = 0) {
      const context = await browser.newContext({
        ignoreHTTPSErrors: true, hasTouch: true, reducedMotion: 'reduce', userAgent: controls.wallAgent,
        viewport: { width: 1920, height: 1080 }, timezoneId: 'America/New_York',
      })
      await context.route(url => /^https?:$/.test(url.protocol) && url.origin !== origin, route => route.abort())
      const page = await context.newPage()
      page.setDefaultTimeout(12_000)
      // `held` keeps back the answers to reads, `stuck` those to a change. `makes`: whether that change is made.
      // `refuse` is the status that reads get instead of an answer.
      const wall = { name, form, context, page, id: test => page.getByTestId(test), link: 0, asked: [], changes: [], faults: [], held: undefined, stuck: undefined, refuse: undefined, no: false, makes: true }
      page.on('pageerror', error => wall.faults.push(error.message))
      page.on('websocket', socket => {
        let counted = false
        socket.on('framereceived', ({ payload }) => {
          const message = JSON.parse(String(payload))
          if (counted || message.type !== 'snapshot' || !message.available || message.viewId !== 'home') return
          counted = true
          wall.link += 1
        })
      })
      // A gateway that has started again counts its sessions from 1 again. So does every connection here. And Home
      // shows the schools that are saved, as `window.schools` tells them.
      await page.addInitScript(all => {
        window.schools = all.slice(0, 2)
        const { get } = Object.getOwnPropertyDescriptor(MessageEvent.prototype, 'data')
        const links = new WeakMap()
        Object.defineProperty(MessageEvent.prototype, 'data', { get() {
          const data = get.call(this)
          if (typeof data !== 'string') return data
          const epochs = links.get(this.target) ?? []
          links.set(this.target, epochs)
          const own = data.replace(/"epoch":(\d+)/, (_, epoch) => {
            if (!epochs.includes(epoch)) epochs.push(epoch)
            return `"epoch":${epochs.indexOf(epoch) + 1}`
          })
          return own.includes('"lunchMenus"') ? JSON.stringify(JSON.parse(own, (key, value) => key !== 'lunchMenus' ? value : {
            ...value, schools: all.map(title => ({ title, status: 'normal', days: [], ...(!window.schools.includes(title) && { other: true }) })),
          })) : own
        } })
      }, SCHOOLS)
      const answered = async (route, body) => {
        const link = wall.link
        wall.asked.push(body.op)
        if (form.read.includes(body.op)) {
          await wall.held
          if (wall.refuse) return route.fulfill({ status: wall.refuse, body: '' })
          return route.fulfill({ json: form.answer(body, link) }).catch(() => {})
        }
        wall.changes.push(body.op)
        if (wall.no) return route.fulfill({ status: 422, body: '' })
        if (!form.fits(body, link)) return route.fulfill({ status: 409, body: '' })
        if (wall.makes) {
          form.save(body)
          house.changes[name] += 1
        }
        await wall.stuck
        return route.fulfill({ json: form.answer(body, link) }).catch(() => {})
      }
      await page.route('**/assets/card-actions', route => {
        const { name: card, body } = route.request().postDataJSON()
        return card === name ? answered(route, body) : route.fulfill({ status: 403, body: '' })
      })
      await page.route('**/assets/photo-settings', route => name === 'photos'
        ? answered(route, route.request().method() === 'GET' ? {} : route.request().postDataJSON()) : route.fulfill({ status: 403, body: '' }))
      await prepare(page)
      await page.goto(`${origin}/`)
      await wall.id('group-weather').waitFor()
      walls[at] = wall
    }
    await Promise.all(Object.entries(forms).map(([name, form], at) => hang(name, form, undefined, at)))
    const able = wall => wall.form.key(wall).and(wall.page.locator(':enabled'))
    const says = (wall, words) => wall.id('detail').getByRole('status').filter({ hasText: words }).first().waitFor()
    const unsaved = wall => wall.id('detail').locator('[data-unsaved]').count()
    /** Keeps back answers until the function it gives is called. */
    const hold = what => {
      const free = []
      for (const wall of walls) wall[what] = new Promise(resolve => free.push(resolve))
      return () => { for (const [at, wall] of walls.entries()) { wall[what] = undefined; free[at]() } }
    }
    /** The gateway starts again under the open sheets. `away` looks at them while there is no link. */
    async function restart(away = async () => {}) {
      const before = walls.map(wall => wall.link)
      await each(({ id }) => id('detail').evaluate(sheet => { sheet.dataset.opened = 'once' }))
      await each(({ context }) => context.setOffline(true))
      await send('disconnect')
      await each(away)
      await each(({ page }) => page.evaluate(schools => { window.schools = schools }, house.schools))
      assert.deepEqual(walls.map(wall => wall.link), before, 'the link is still down')
      await each(({ context }) => context.setOffline(false))
      await until('a new session everywhere', () => walls.every((wall, at) => wall.link > before[at]))
    }
    /** What each wall has sent up to now, in all. Nothing goes out by itself, and nothing twice. */
    const sent = Object.fromEntries(walls.map(({ name }) => [name, []]))
    const quiet = (wall, why) => assert.deepEqual(wall.changes, sent[wall.name], `${wall.name}: ${why}`)
    /** Taps the key of each form, and keeps its answer back until the link has gone. `then` happens before the next session. */
    async function lose(makes, then = () => {}, key = able) {
      const answer = hold('stuck')
      for (const wall of walls) wall.makes = makes
      await each(async wall => {
        const at = key(wall)
        if (!at) return
        await at.tap()
        await until(wall.name + ': a change on its way', () => wall.changes.length > sent[wall.name].length)
        sent[wall.name].push(wall.changes.at(-1))
      })
      then()
      await restart()
      answer()
    }
    const kept = async (wall, stage, why) => {
      assert.equal(await wall.form.holds(wall), wall.form.typed[stage - 1], `${wall.name}: ${why}`)
      assert.equal(await wall.page.locator('[data-testid="detail"][data-opened="once"]').count(), 1, `${wall.name}: the same sheet`)
    }

    // The card of photos comes with an album.
    await send('week new_album')
    await each(async wall => {
      const { form, id } = wall
      await (form.group === 'photos' ? id('group-photos').getByTitle('Photo settings') : id('group-' + form.group)).tap()
      await id('detail').waitFor()
      if (form.group === 'photos') await id('photo-settings').waitFor()
      await form.open(wall)
      await form.type(wall, 1)
      await able(wall).waitFor()
    })

    // The link goes away in the middle of it. Typing goes on, and nothing can be sent until the new session has answered.
    let free = hold('held')
    await restart(async wall => {
      await until(wall.name + ' is paused', () => wall.form.key(wall).isDisabled())
      await wall.form.type(wall, 2)
      wall.asked.length = 0
    })
    await until('a read in the new session', () => walls.every(wall => wall.asked.length))
    await each(async wall => {
      await kept(wall, 2, 'what was typed is there before the answer')
      assert.ok(await wall.form.key(wall).isDisabled(), `${wall.name}: it cannot be sent yet`)
    })
    // That answer comes when yet another session has begun, and frees nothing there.
    const late = free
    const first = walls.map(wall => wall.held)
    free = hold('held')
    await restart()
    await until('a read in the session after that', () => walls.every(wall => wall.asked.length > 1))
    late()
    await Promise.all(first)
    free = (again => () => { again(); free = undefined })(free)
    await walls[0].page.waitForTimeout(500)
    free()
    await each(async wall => {
      await able(wall).waitFor()
      await kept(wall, 2, 'what was typed is there after it')
      assert.ok(await unsaved(wall), `${wall.name}: and still counts as not saved`)
      quiet(wall, 'nothing went out by itself')
    })

    /**
     * The next session refuses the first read, each time in another way. What is typed stays, the sheet says what is
     * wrong, and asks until there is an answer.
     */
    async function refused(then) {
      const answers = [403, 404, 422]
      for (const [at, wall] of walls.entries()) wall.refuse = answers[at]
      await restart()
      await each(async wall => {
        await wall.id('first-read').filter({ hasText: 'are unavailable. The panel tries again by itself.' }).waitFor()
        await then(wall, 'what was typed is there after a refusal')
        assert.ok(await wall.form.key(wall).isDisabled(), `${wall.name}: it cannot be sent`)
        wall.refuse = undefined
        await able(wall).waitFor()
        await then(wall, 'and after the answer')
        assert.equal(await wall.id('first-read').count(), 0)
        assert.ok(await unsaved(wall))
      })
    }
    await refused((wall, why) => kept(wall, 2, why))
    for (const wall of walls) quiet(wall, 'a refusal sends nothing')

    // The session ends while a change is on its way, and it was not made. The form can send it again, and does not do so itself.
    await lose(false)
    await each(async wall => {
      await says(wall, wall.form.unsure)
      await able(wall).waitFor()
      await kept(wall, 2, 'the draft is there after a change that was lost')
      quiet(wall, 'sent once')
    })

    // Somebody else changes the same thing meanwhile. The draft stays to be read, and is not put on top of that.
    const others = () => {
      for (const [name, { other }] of Object.entries(forms)) {
        other()
        house.changes[name] += 1
      }
    }
    others()
    await restart()
    await each(async wall => {
      await says(wall, wall.form.taken)
      await kept(wall, 2, 'the draft is there beside the other change')
      if (wall.name !== 'photos') assert.ok(await wall.form.key(wall).isDisabled(), `${wall.name}: it cannot replace the other change`)
      quiet(wall, 'nothing went out on top of it')
    })
    const reload = () => each(async wall => {
      const { form, id } = wall
      await id('detail').getByRole('button', { name: form.reload, exact: true }).tap()
      if (form.discard) await id('detail').getByRole('button', { name: form.discard, exact: true }).tap()
      await until(wall.name + ' starts anew', async () => !await unsaved(wall))
    })
    /** The house changes and the gateway starts again. A form without a draft just shows what the next session reads. */
    const anew = async () => {
      reset()
      for (const wall of walls) wall.asked.length = 0
      await restart()
      await until('a read in the new session', () => walls.every(wall => wall.asked.length))
      await walls[0].page.waitForTimeout(500)
    }
    const retype = stage => each(async wall => {
      await wall.form.open(wall)
      await wall.form.type(wall, stage)
      await able(wall).waitFor()
    })
    await reload()
    await anew()

    // The same, while a change is on its way that was not made. That one is not taken for it.
    await retype(1)
    await lose(false, others)
    await each(async wall => {
      await says(wall, wall.form.taken)
      await kept(wall, 1, 'the draft is there beside the other change')
      quiet(wall, 'nothing went out on top of it')
    })
    assert.deepEqual([house.title, house.schools.join(), house.filter], ['Road trip', 'West', 'Mountains'])
    await reload()
    await anew()

    // This time the change was made, and only its answer got lost. The next session sees that.
    await retype(1)
    await lose(true)
    await each(async wall => {
      await says(wall, wall.form.made)
      assert.equal(await unsaved(wall), 0, `${wall.name}: nothing is left to save`)
    })
    assert.deepEqual([house.title, house.schools.join(), house.filter], ['Half a', SCHOOLS.join(), 'Half a'])
    await walls[0].page.waitForTimeout(1500)
    for (const wall of walls) quiet(wall, 'sent once')

    // The old gateway passed a change on just before it ended, and the first read comes too early to show it. A new
    // countdown and a fetch of photos must not happen twice for that.
    const [countdown, , photos] = walls
    const add = async () => {
      await countdown.id('countdown-add').and(countdown.page.locator(':enabled')).tap()
      await forms.countdown.form(countdown).getByLabel('Title', { exact: true }).fill('School play')
      await forms.countdown.form(countdown).getByLabel(/^Date and time/).fill(`${Number(month.slice(0, 4)) + 1}-05-04T18:30`)
    }
    await add()
    await photos.id('detail').getByRole('button', { name: /^Filters/ }).tap()
    await lose(false, undefined, wall => wall === countdown ? able(wall)
      : wall === photos ? wall.id('photo-settings').getByRole('button', { name: /^Fetch .* now$/ }).and(wall.page.locator(':enabled')) : undefined)
    await says(countdown, forms.countdown.unsure)
    await says(photos, 'Fetch not confirmed')
    assert.equal(await forms.countdown.holds(countdown), 'School play')
    await walls[0].page.waitForTimeout(2500)
    for (const wall of walls) quiet(wall, 'the form does not ask for it again')
    // Now it arrives. Whoever taps again after all does not add a second one.
    const [draft] = [{ title: 'School play', subtitle: '', target: `${Number(month.slice(0, 4)) + 1}-05-04T18:30`, prompt: '',
      style: { size: 50, titleSize: 24, position: 70, titlePosition: 8, color: '#ffd24a', shadow: true } }]
    house.added.push(draft)
    house.changes.countdown += 1
    countdown.makes = true
    await able(countdown).tap()
    await says(countdown, forms.countdown.taken)
    sent.countdown.push('add')
    quiet(countdown, 'the second tap was sent')
    assert.equal(house.added.length, 1, 'and refused')
    await countdown.id('detail').getByRole('button', { name: forms.countdown.reload, exact: true }).tap()
    await countdown.id('countdown-edit').filter({ hasText: 'School play' }).waitFor()
    // A refusal is still one in the next session, with the draft. It is not made out to be open.
    await add()
    countdown.no = true
    await able(countdown).tap()
    await says(countdown, forms.countdown.no)
    sent.countdown.push('add')
    countdown.no = false
    await restart()
    await able(countdown).waitFor()
    await says(countdown, forms.countdown.no)
    assert.equal(await forms.countdown.holds(countdown), 'School play')
    quiet(countdown, 'a refused change is not sent again')
    // One that was made before the first read is seen there, and the form closes.
    await lose(true, undefined, wall => wall === countdown ? able(wall) : undefined)
    await says(countdown, forms.countdown.made)
    assert.equal(await countdown.id('countdown-edit').filter({ hasText: 'School play' }).count(), 2, 'one more than before')
    assert.deepEqual([house.added.length, house.fetches], [2, 0])
    for (const wall of walls) quiet(wall, 'sent once')

    // Three numbers have a key of their own beside the forms, and are drafts like the rest. What somebody else set
    // meanwhile is said and not replaced. A photo revision does not count the frame's numbers.
    await anew()
    await photos.id('detail').getByRole('button', { name: /^Filters/ }).tap()
    const words = { countdown: forms.countdown.taken, photos: forms.photos.taken }
    const slider = countdown.id('detail').getByLabel(/^Slide interval/)
    const number = label => photos.id('detail').getByLabel(label, { exact: true })
    const [every, after] = [number('Change photo every'), number('Resume after pause')]
    const keys = { countdown: countdown.id('detail').getByRole('button', { name: 'Save interval' }), photos: photos.id('detail').getByRole('button', { name: 'Set', exact: true }) }
    /** The numbers that are typed here, those that the house has by the next session, and who is told of it. */
    async function numbers(typed, others, told, why) {
      const fields = [slider, every, after]
      for (const [at, value] of typed.entries()) if (value) await fields[at].fill(String(value))
      Object.assign(house, others)
      house.changes.countdown += 1
      for (const wall of walls) wall.asked.length = 0
      await restart()
      await until('a read in the new session', () => walls.every(wall => wall.asked.length))
      for (const wall of [countdown, photos]) {
        if (told.includes(wall.name)) {
          await says(wall, words[wall.name])
          assert.equal(await keys[wall.name].isDisabled(), true, `${wall.name}: ${why}, and it cannot replace that`)
        } else await (wall === photos ? keys.photos : countdown.id('detail').getByRole('button', { name: 'Reload', exact: true })).and(wall.page.locator(':enabled')).waitFor()
        assert.equal(await wall.id('detail').getByText(words[wall.name]).count(), told.includes(wall.name) ? 1 : 0, `${wall.name}: ${why}`)
        quiet(wall, 'a number goes out only with its key')
      }
      for (const [at, value] of typed.entries()) if (value) assert.equal(await fields[at].inputValue(), String(value), `${why}: what was set here stays to be read`)
    }
    await numbers([50, 50], {}, [], 'nobody else')
    assert.equal(await keys.countdown.isEnabled(), true, 'it can be saved in the next session')
    await numbers([50, 50], { seconds: 40, every: 40 }, ['countdown', 'photos'], 'somebody else set another')
    await countdown.id('detail').getByRole('button', { name: 'Reload', exact: true }).tap()
    await photos.id('detail').getByRole('button', { name: 'Reload', exact: true }).tap()
    await until('the numbers of the house', async () => await slider.inputValue() === '40' && await every.inputValue() === '40')
    // The same number from both sides is no conflict. The frame's second number is looked at as well.
    await numbers([60, , 900], { seconds: 60, after: 300 }, ['photos'], 'somebody else was there too')
    assert.equal(await keys.countdown.isDisabled(), true, 'nothing is left to save')
    assert.equal(await unsaved(countdown), 0)
    await photos.id('detail').getByRole('button', { name: 'Reload', exact: true }).tap()
    await until('the second number of the house', async () => await after.inputValue() === '300')
    // Revert gives up the filter only. What somebody else set is still said, and Set cannot replace it.
    await every.fill('50')
    await photos.form.open(photos)
    await photos.form.type(photos, 1)
    await numbers([], { every: 45 }, ['photos'], 'a filter is changed as well')
    await photos.id('detail').getByRole('button', { name: 'Revert', exact: true }).tap()
    await photos.form.key(photos).waitFor({ state: 'detached' })
    assert.equal(await photos.id('detail').getByText(words.photos).count(), 1, 'Revert: the other change is still said')
    assert.deepEqual([await every.inputValue(), await keys.photos.isDisabled()], ['50', true], 'Revert: the number stays and cannot be sent')
    await photos.id('detail').getByRole('button', { name: 'Reload', exact: true }).tap()
    await until('the number of the house', async () => await every.inputValue() === '45')
    assert.equal(await photos.id('detail').getByText(words.photos).count(), 0)
    // Set sends one of the two numbers. The other one stays as it was typed.
    const frame = async () => [await every.inputValue(), await after.inputValue(), await keys.photos.count(), await keys.photos.last().isDisabled()]
    await every.fill('50')
    await after.fill('900')
    await keys.photos.first().tap()
    await until('one key less', async () => await keys.photos.count() === 1)
    assert.deepEqual([await frame(), house.every, house.after], [['50', '900', 1, false], 50, 300], 'the second number waits for its own key')
    // What somebody else has set by then is said, and not replaced.
    house.after = 120
    await every.fill('70')
    await keys.photos.first().tap()
    await says(photos, words.photos)
    assert.deepEqual([await frame(), house.every, house.after], [['70', '900', 1, true], 70, 120], 'the other change is said')
    sent.photos.push('interval', 'interval')
    quiet(photos, 'each Set sends its own number')
    await photos.id('detail').getByRole('button', { name: 'Reload', exact: true }).tap()
    await until('both numbers of the house', async () => await after.inputValue() === '120')
    assert.deepEqual(await every.inputValue(), '70')

    // What is typed for a list and not added is not left behind unseen, whichever key somebody goes on with.
    const sheet = photos.id('detail')
    const line = sheet.locator('.left')
    const key = name => sheet.getByRole('button', { name, exact: true })
    /** The key sends nothing and leaves nothing. A line that is in view says what to do, and the text stays. */
    async function stops(name, field, text) {
      await key(name).tap()
      await line.getByText(`Add or clear “${text}” first.`, { exact: true }).waitFor()
      assert.equal(await line.count(), 1)
      const box = await photos.id('photo-content').boundingBox()
      for (const [what, at] of [['line', line], ['field', field]]) {
        const { y, height } = await at.boundingBox()
        assert.ok(y >= box.y - 1 && y + height <= box.y + box.height + 1, `${name}: the ${what} is in view`)
      }
      assert.equal(await field.inputValue(), text, `${name}: the text stays`)
      quiet(photos, `${name}: a name that is not added`)
    }
    await photos.form.open(photos)
    const person = sheet.getByLabel('People', { exact: true })
    for (const name of ['Save changes', 'Filters · 1', 'Preferences', '+ Add filter']) {
      await person.fill('Ada')
      assert.equal(await line.count(), 0, 'nothing is said while somebody types')
      await stops(name, person, 'Ada')
      await key('Clear').tap()
      await line.waitFor({ state: 'detached' })
      assert.deepEqual([await person.inputValue(), await unsaved(photos)], ['', 0])
    }
    await person.fill('Ada')
    await stops('Save changes', person, 'Ada')
    await key('Add').tap()
    await key('Remove Ada').waitFor()
    assert.equal(await line.count(), 0)
    await key('Revert').tap()
    await key('Preferences').tap()
    const favorite = sheet.getByLabel('Add a favorite person')
    const city = sheet.getByRole('group', { name: 'Add a location alias', exact: true }).getByLabel('City', { exact: true })
    await favorite.selectOption('Bea')
    // The field is out of sight when somebody saves.
    await photos.id('photo-content').evaluate(form => { form.scrollTop = form.scrollHeight })
    await stops('Save changes', favorite, 'Bea')
    await key('Clear').tap()
    await city.fill('Example Town')
    await stops('Filters · 1', city, 'Example Town')
    await key('Clear').tap()
    await line.waitFor({ state: 'detached' })
    await key('Filters · 1').tap()
    assert.equal(await unsaved(photos), 0)

    // A display that comes back as a viewer loses the form and the draft, and asks for nothing.
    await anew()
    await each(async wall => {
      const { form, id } = wall
      if (wall.name === 'photos') await id('detail').getByRole('button', { name: /^Filters/ }).tap()
      await form.open(wall)
      // The draft has the names of before, until the form is read again.
      if (wall.name === 'photos') await form.type(wall, 2)
      else if (wall.name === 'countdown') await form.type(wall, 2)
      else await form.type(wall, 1)
      assert.ok(await unsaved(wall))
      wall.tools = await wall.context.newCDPSession(wall.page)
    })
    const agent = userAgent => wall => wall.tools.send('Emulation.setUserAgentOverride', { userAgent })
    await restart(agent(controls.spectatorAgent))
    await each(async wall => {
      await wall.form.form(wall).waitFor({ state: 'detached' })
      wall.asked.length = 0
    })
    await walls[0].page.waitForTimeout(2500)
    await each(async wall => {
      assert.deepEqual([wall.asked, await unsaved(wall), await wall.id('first-read').count()], [[], 0, 0], `${wall.name}: a viewer`)
    })
    await restart(agent(controls.wallAgent))
    await each(async wall => {
      if (wall.name === 'photos') await wall.form.form(wall).waitFor()
      else if (wall.name === 'countdown') await wall.id('countdown-manage').and(wall.page.locator(':enabled')).waitFor()
      else await wall.id('detail').locator('[data-testid^="lunch-settings-"]:enabled').waitFor()
      await wall.form.open(wall)
      assert.equal(await unsaved(wall), 0, `${wall.name}: the draft does not come back with the rights`)
      assert.ok(!wall.form.typed.includes(await wall.form.holds(wall)), `${wall.name}: it shows what is saved`)
      quiet(wall, 'nothing after that')
      assert.deepEqual(wall.faults, [])
      await wall.context.close()
    })

    // A drawing, and a form for the library in which only a creator and stars were tapped, are drafts without a word typed.
    // They outlast a refusal as well, and hold back the page's own reload for a new version. The browser's clock jumps.
    walls.length = 0
    const released = async page => {
      await movingClock(page)
      await page.route('**/version.json*', route => route.fulfill({ json: { version: 'next-build' } }))
    }
    await hang('board', board, released)
    const [{ id, page, changes, faults }] = walls
    const minute = 60_000
    /** Lets the minutes pass, and then the few seconds after which a held reload looks again. */
    const pass = async (ms, on = page) => {
      for (const step of [ms, 6000]) {
        await on.clock.fastForward(step)
        await on.waitForTimeout(250)
      }
    }
    const reloaded = (on = page) => on.url().includes('panelVersion=')
    await id('group-board').tap()
    await id('board-tabs').getByRole('button', { name: 'Paint' }).tap()
    await id('board-draw').waitFor()
    assert.equal(await unsaved(walls[0]), 0, 'an empty drawing is no draft')
    await id('board-draw').tap()
    await able(walls[0]).waitFor()
    await refused(async (wall, why) => assert.equal(await wall.form.holds(wall), 1, 'a drawing: ' + why))
    await pass(2 * minute)
    assert.equal(reloaded(), false, 'a drawing holds a new version')
    await id('board-compose').getByRole('button', { name: 'Save…' }).tap()
    await id('board-compose').getByRole('button', { name: 'Ada' }).tap()
    await id('board-compose').getByRole('button', { name: '5 ★' }).tap()
    await id('detail').getByRole('button', { name: 'Clear', exact: true }).tap()
    assert.equal(await board.holds(walls[0]), 0)
    await pass(2 * minute)
    assert.equal(reloaded(), false, 'so does a form for the library')
    assert.equal(await id('board-compose').getByRole('button', { name: '5 ★' }).getAttribute('aria-pressed'), 'true')
    await pass(8 * minute)
    await page.waitForURL(/panelVersion=/)
    assert.deepEqual([changes, faults], [[], []], 'ten minutes after the last touch the new version comes, and nothing was sent')

    // It waits for the other forms in the same way, whether something was typed, ticked or moved, but not for one that
    // is only open.
    await walls[0].context.close()
    walls.length = 0
    reset()
    const drafts = [
      ['countdown', wall => wall.form.type(wall, 1)], ['lunch', wall => wall.form.type(wall, 1)], ['photos', wall => wall.form.type(wall, 1)],
      ['countdown', ({ id }) => id('detail').getByLabel(/^Slide interval/).fill('50'), ({ id }) => id('countdown-manage').and(id('detail').locator(':enabled')).tap()],
      ['lunch', null],
    ]
    await Promise.all(drafts.map(([name], at) => hang(name, forms[name], released, at)))
    await each(async (wall, at) => {
      const [name, change, open = wall.form.open] = drafts[at]
      const what = `${name}, ${change ? 'draft' : 'only open'} (${at})`
      await (name === 'photos' ? wall.id('group-photos').getByTitle('Photo settings') : wall.id('group-' + wall.form.group)).tap()
      await wall.id('detail').waitFor()
      if (name === 'photos') await wall.id('photo-settings').waitFor()
      await open(wall)
      await change?.(wall)
      await pass(2 * minute, wall.page)
      if (!change) return wall.page.waitForURL(/panelVersion=/)
      assert.equal(reloaded(wall.page), false, what + ': a new version waits')
      if (at < 3) assert.equal(await wall.form.holds(wall), wall.form.typed[0], what)
      await pass(9 * minute, wall.page)
      await wall.page.waitForURL(/panelVersion=/)
      assert.deepEqual([wall.changes, wall.faults], [[], []], what + ': nothing was sent')
    })
  } catch (error) {
    for (const { name, page, asked, changes, link, faults } of walls.filter(Boolean)) {
      const text = await page.getByTestId('detail').innerText({ timeout: 500 }).catch(() => 'no sheet')
      console.error(JSON.stringify({ name, link, asked: asked.slice(-12), changes, faults, text: text.slice(0, 700) }))
    }
    throw error
  } finally {
    await browser.close()
    proc.stdin.end('finish\n')
    const [code] = await exited
    assert.equal(code, 0)
  }
}

run().then(() => console.log('Forms on a sheet: countdown, lunch, photos and the Board keep a draft over a gateway restart and a refused read, send nothing by themselves and nothing twice.'),
  error => { console.error(error); process.exitCode = 1 })
