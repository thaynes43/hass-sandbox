import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  answered, explain, failure, inLibrary, isSet, keptIdea, readBoard, serial, settingsChanges, settingsProblem, settle, showsAuto, showsSent, stuck, SLOW, unread,
  type BoardField, type BoardRead, type Setting,
} from '../src/core/board-actions.ts'
import { BLANK, cellAt, CHARACTERS, layoutText, paint } from '../src/core/board-text.ts'

// Board changes (OP1417). Every frame, name and reading here is made up.

const token = (char: string) => char.repeat(24)
const HELLO = layoutText('made up').frame
const rows = (frame: string) => frame.match(/.{22}/g) as string[]
const now = async () => {}
const alive = () => true

function raw(board: Record<string, unknown> = {}, patch: Record<string, unknown> = {}) {
  return {
    board: { rev: token('a'), source: 'clock', frame: BLANK, sleeping: false, manual: false, ...board },
    library: { message: 2, art: 1 }, creators: ['Guest'], ai: { picture: { asked: [], kept: {} }, message: { asked: [], kept: {} } }, grants: ['send', 'library'],
    autos: [{ auto: 'weather', name: 'Weather', about: '', frame: null, rev: token('c'), on: true, next: 1800000000, settings: { ttl_minutes: 60, should_expire: true, time_list: ['07:30', '15:00'] } }],
    ...patch,
  }
}
const read = (board: Record<string, unknown> = {}, patch: Record<string, unknown> = {}): BoardRead => readBoard(raw(board, patch))

test('text is centered, wrapped at words and always a whole frame', () => {
  assert.equal(HELLO.length, 132)
  assert.equal(rows(HELLO)[2], '       MADE UP        ')
  const long = layoutText('one two three four five six seven')
  assert.deepEqual(rows(long.frame).map(row => row.trim()).filter(Boolean), ['ONE TWO THREE FOUR', 'FIVE SIX SEVEN'])
  assert.deepEqual(rows(layoutText('x'.repeat(25)).frame).map(row => row.trim()).filter(Boolean), ['X'.repeat(22), 'XXX'])
  assert.deepEqual(rows(layoutText('a\n\nb').frame).map(row => row.trim()), ['', 'A', '', 'B', '', ''])
  for (const text of ['', '   ', '\n\n']) assert.deepEqual(layoutText(text), { frame: BLANK, over: 0, missing: [], live: false })
})

test('a border takes the edge and leaves twenty by four', () => {
  const { frame, over } = layoutText('1\n2\n3\n4\n5', 'e')
  assert.equal(over, 1)
  assert.equal(rows(frame)[0], 'e'.repeat(22))
  assert.equal(rows(frame)[5], 'e'.repeat(22))
  for (const row of rows(frame).slice(1, 5)) assert.match(row, /^e {9}\d {10}e$/)
  assert.equal(layoutText('hi', 'z').frame, layoutText('hi').frame)
  assert.equal(layoutText('1\n2\n3\n4\n5\n6').over, 0)
  assert.equal(layoutText('1\n2\n3\n4\n5\n6\n7').over, 1)
})

test('typed text can never become a colour tile and lost characters are named', () => {
  assert.doesNotMatch(layoutText('abcdefgh').frame, /[a-h]/)
  assert.deepEqual(layoutText('Café “ok” it’s—fine…').missing, [])
  assert.equal(layoutText('Café “ok”').frame.trim(), 'CAFE "OK"')
  const odd = layoutText('{sensor.made_up} 🎉🎉')
  assert.deepEqual(odd.missing, ['{', '_', '}', '🎉'])
  for (const text of ['🎉', 'ß', '½', '\u0000', '\ue000', '<b>', '😀'.repeat(50), 'İ']) {
    const { frame } = layoutText(text)
    assert.ok(frame.length === BLANK.length && [...frame].every(cell => (' °' + CHARACTERS).includes(cell)), text)
  }
})

test('painting changes one cell on the board only', () => {
  assert.equal(paint(BLANK, 23, 'a').indexOf('a'), 23)
  assert.equal(paint(paint(BLANK, 23, 'a'), 23, ' '), BLANK)
  assert.equal(paint(BLANK, 131, 'A'), BLANK.slice(1) + 'A')
  // A finger beside the board gives -1, and nothing else that is no cell.
  assert.equal(paint(BLANK, -1, 'a'), BLANK)
  const box = { left: 100, top: 50, width: 220, height: 60 }
  assert.equal(cellAt(100, 50, box), 0)
  assert.equal(cellAt(319, 109, box), 131)
  for (const [x, y] of [[99, 50], [320, 50], [100, 49], [100, 110]]) assert.equal(cellAt(x, y, box), -1)
  assert.equal(cellAt(0, 0, { left: 0, top: 0, width: 0, height: 0 }), -1)
})

// What a reading holds is the gateway's to check: gateway/tests/test_board_actions.py.
test('a reading is kept as sent and answers only for the grants it names', () => {
  const good = read()
  const { can, ...rest } = good
  assert.deepEqual(rest, raw())
  assert.deepEqual(['send', 'library', 'art', 'message', 'schedule'].map(can), [true, true, false, false, false])
})

test('only a reading that shows the change is success', () => {
  const before = read()
  assert.equal(showsSent(before, HELLO)(read({ manual: true, frame: HELLO })), true)
  // Another person's message, and an automation that happens to show the same cells.
  assert.equal(showsSent(before, HELLO)(read({ manual: true })), false)
  assert.equal(showsSent(before, HELLO)(read({ frame: HELLO })), false)
  const held = read({ manual: true, frame: HELLO })
  assert.equal(showsSent(held, HELLO)(held), false)
  assert.equal(showsSent(read({ frame: HELLO }), HELLO)(held), true)
  assert.equal(showsSent(held)(read({ manual: true, frame: null })), false)
  assert.equal(showsSent(held)(held), false)
  // The same words sent again are another message to the gateway. New values in the one before are not,
  // and neither is a board that went to sleep, which also changes the revision.
  const again = { rev: token('b'), manual: true, frame: HELLO }
  assert.equal(showsSent(held, HELLO)(read(again)), true)
  assert.equal(showsSent(held)(read({ ...again, frame: BLANK })), true)
  assert.equal(showsSent(held)(read({ manual: true })), false)
  assert.equal(showsSent(held)(read({ ...again, sleeping: true })), false)
  assert.equal(showsAuto(before, 'clock')(before), false)
  assert.equal(showsAuto(before, 'clock')(read({ frame: HELLO })), true)
  assert.equal(showsAuto(before, 'weather')(read({ frame: HELLO })), false)
  assert.equal(showsAuto(before, 'weather')(read({ source: 'weather' })), true)
  // The controller has chosen it, whether the board has taken it or not. That it has not is a fault, but for a board that sleeps.
  for (const [waits, sleeping, wrong] of [['The board does not answer.', false, true], ['It shows later.', true, false], ['', false, false], [undefined, false, false]] as const) {
    const now = read({ manual: true, frame: HELLO, waits, sleeping })
    assert.deepEqual([showsSent(before, HELLO)(now), stuck(now)], [true, wrong])
    assert.deepEqual([showsSent(before, HELLO)(read({ waits, sleeping })), stuck(read({ waits, sleeping }))], [false, wrong], 'another one waits')
  }
  assert.equal(isSet('weather', { time_list: ['15:00', '07:30'], ttl_minutes: 60 }, true)(before), true)
  assert.equal(isSet('weather', {}, false)(before), false)
  assert.equal(isSet('clock', {})(before), false)
})

test('a library write is done when the gateway finds exactly that item, or no longer finds it', async () => {
  const asked: unknown[] = []
  const item = { name: 'Kite', by: 'Ada', rating: 4, note: 'not sent', item: token('e') }
  const answers = (saved: unknown) => async (body: unknown) => { asked.push(body); return { saved } }
  assert.equal(await inLibrary(answers(true), item, 'art', HELLO)(), true)
  assert.deepEqual(asked, [{ op: 'saved', name: 'Kite', creator: 'Ada', rating: 4, category: 'art', frame: HELLO }])
  assert.equal(await inLibrary(answers(false), item, 'art')(), false)
  assert.equal(await inLibrary(answers(false), item, 'art', null, false)(), true)
  assert.equal(await inLibrary(answers(true), item, 'art', null, false)(), false)
  // What the write said of live values is looked for too.
  const said: unknown[] = []
  const live = { text: 'SHED [Shed]', every: 5 }
  assert.equal(await inLibrary(async body => { said.push(body); return { saved: true } }, item, 'message', HELLO, true, { live })(), true)
  assert.deepEqual(said, [{ op: 'saved', name: 'Kite', creator: 'Ada', rating: 4, category: 'message', frame: HELLO, live }])
  // An answer that did not come shows nothing, for a deletion too.
  const lost = async () => { throw new Error('unavailable') }
  for (const there of [true, false]) assert.equal(await inLibrary(lost, item, 'art', null, there)(), false)
})

test('a write is sent once and then only read', async () => {
  const sent: string[] = []
  const replies = [raw(), raw(), raw({ manual: true, frame: HELLO })]
  const ask = async (body: Record<string, unknown>) => {
    sent.push(String(body.op))
    return body.op === 'read' ? replies.shift() : { status: 'sent' }
  }
  const outcome = await settle(ask, { op: 'send' }, showsSent(read(), HELLO), [1, 1, 1, 1], alive, now)
  assert.equal(outcome.done, true)
  assert.deepEqual(sent, ['send', 'read', 'read', 'read'])
})

test('an answer that was lost is looked for and never repeated', async () => {
  for (const [landed, done] of [[true, true], [false, false]]) {
    const sent: unknown[] = []
    const outcome = await settle(async body => {
      sent.push(body.op)
      if (body.op !== 'read') throw new Error('timeout')
      return landed ? raw({ manual: true, frame: HELLO }) : raw()
    }, { op: 'send' }, showsSent(read(), HELLO), [1, 1], alive, now)
    assert.equal(outcome.done, done)
    assert.equal(outcome.code, done ? undefined : 'unconfirmed')
    assert.equal(sent.filter(op => op === 'send').length, 1)
  }
})

const desk = (asked: unknown[], kept: Record<string, boolean> = {}) => raw({}, { ai: { picture: { asked, kept }, message: { asked: [], kept: {} } } })

test('a request to AI is followed until its own answer is there', async () => {
  const other = { id: 'other1', busy: false, frame: BLANK }
  const readings = [desk([]), desk([other]), new Error('busy'), desk([other, { id: 'mine01', busy: true }]), desk([{ id: 'mine01', busy: false, frame: HELLO }])]
  const seen: BoardRead[] = [], ops: unknown[] = []
  const made = await answered(async ({ op }) => {
    ops.push(op)
    const next = readings.shift()
    if (next instanceof Error) throw next
    return next
  }, 'picture', 'mine01', next => seen.push(next), alive, now)
  assert.equal(made.frame, HELLO)
  assert.deepEqual([new Set(ops), ops.length, seen.length], [new Set(['read']), 5, 4], 'it only reads, and shows what it read')
})

test('a picture that is finished while the link is away is there when it is back', async () => {
  let away = 100
  const made = await answered(async () => {
    away -= 1
    if (away > 0) throw new Error('unavailable')
    return desk([{ id: 'mine01', busy: false, frame: HELLO }])
  }, 'picture', 'mine01', () => {}, alive, now)
  assert.equal(made.frame, HELLO)
})

test('a request to AI that got lost, or never ends, is told as a failure', async () => {
  let count = 0
  const ask = (rows: unknown[]) => async () => { count += 1; return desk(rows) }
  assert.match((await answered(ask([]), 'picture', 'mine01', () => {}, alive, now)).why ?? '', /did not answer/)
  assert.equal(count, 6, 'a request that nobody knows is not waited for')
  count = 0
  assert.match((await answered(ask([{ id: 'mine01', busy: true }]), 'picture', 'mine01', () => {}, alive, now)).why ?? '', /did not answer/)
  assert.equal(count, SLOW.length)
  assert.equal(SLOW[0], 1, 'what was left of an earlier answer is there at once')
  // The app gives up after 70 seconds and the desk after 80. The screen waits longer than both.
  assert.ok(SLOW.reduce((sum, wait) => sum + wait) > 80)
  // Whoever closes the popup ends the readings.
  count = 0
  await answered(ask([{ id: 'mine01', busy: true }]), 'picture', 'mine01', () => {}, () => count < 2, now)
  assert.equal(count, 2)
})

test('a saved idea is found whatever its capitals, and says whether AI also uses it by itself', () => {
  const saved = readBoard(desk([], { 'A Duck': true, 'a boat': false }))
  assert.deepEqual(keptIdea(saved, 'picture', 'a duck'), ['A Duck', true])
  assert.deepEqual(keptIdea(saved, 'picture', 'a boat'), ['a boat', false])
  assert.equal(keptIdea(saved, 'message', 'a duck'), undefined)
  assert.equal(keptIdea(read({}, { ai: { off: 'Later.' } }), 'picture', 'a duck'), undefined)
})

test('a gateway from before the AI desk leaves everything else of the popup', () => {
  const { ai, ...older } = raw({}, {}) as unknown as Record<string, unknown>
  assert.ok(ai)
  assert.deepEqual(readBoard(older).ai, { off: 'AI ideas come with the next update.' })
  assert.ok(readBoard(older).can('send'))
})

test('a failed repeat send stays unconfirmed while the old manual message is visible', async () => {
  const held = { manual: true, source: 'manual', frame: HELLO }
  const requests: unknown[] = []
  const outcome = await settle(async body => {
    requests.push(body.op)
    if (body.op === 'send') throw new Error('unconfirmed')
    return raw(held)
  }, { op: 'send' }, showsSent(read(held), HELLO), [1, 1], alive, now)
  assert.deepEqual([outcome.done, outcome.code], [false, 'unconfirmed'])
  assert.deepEqual(requests, ['send', 'read', 'read'])
})

test('what the board itself answers needs no proof, and a refusal in its words is none of ours', async () => {
  for (const [answer, done] of [[{ status: 'sent', said: 'It shows at 8:00 AM.' }, true], [{ status: 'sent', said: '' }, true], [{ status: 'refused', said: 'This board knows no school.', no: true }, false]] as const) {
    const sent: unknown[] = []
    const outcome = await settle(async body => { sent.push(body.op); return body.op === 'read' ? raw() : answer }, { op: 'send' }, () => assert.fail('looked for'), [1, 1], alive, now)
    assert.deepEqual([outcome.done, outcome.said, outcome.code, outcome.read?.board.rev], [done, answer.said, undefined, read().board.rev])
    assert.deepEqual(sent, ['send', 'read'])
  }
})

test('a refusal is reported with one fresh reading, and leaving stops the readings', async () => {
  const sent: unknown[] = []
  const refused = await settle(async body => {
    sent.push(body.op)
    if (body.op !== 'read') throw new Error('conflict')
    return raw({ manual: true })
  }, { op: 'send' }, () => true, [1, 1], alive, now)
  assert.deepEqual([refused.done, refused.code, refused.read?.board.manual, sent], [false, 'conflict', true, ['send', 'read']])
  let reads = 0
  const left = await settle(async body => { if (body.op === 'read') reads += 1; return raw() }, { op: 'send' }, () => true, [1, 1], () => false, now)
  assert.deepEqual([left.done, reads], [false, 0])
})

test('failures map to plain text without echoing the server', () => {
  assert.equal(failure(new Error('busy')), 'busy')
  assert.equal(failure(Object.assign(new Error('Request failed'), { code: 'rejected' })), 'rejected')
  for (const odd of [new Error('script.private failed'), null, 'conflict', { code: 7 }]) assert.equal(failure(odd), 'unconfirmed')
  assert.match(explain('unconfirmed'), /before trying again/)
  assert.equal(explain('constructor'), explain(undefined))
  // A list that did not come changed nothing on the board.
  const away = 'The board controller is unavailable.'
  assert.deepEqual([null, new Error('unavailable'), new Error('busy')].map(unread), [away, away, explain('busy')])
})

test('a message with a live value that is refused says what else can be missing', () => {
  assert.match(explain('unavailable', 'save', { text: '[Gate]' }), /live value is not reporting.*take the value out/)
  // Of a change it is certain that it never went out. A list that did not come says that nobody answers, as everywhere on the panel.
  for (const op of [undefined, 'save', 'send', 'plan', 'show']) assert.equal(explain('unavailable', op), 'Not sent. Try again.')
  for (const [code, op] of [['conflict', 'save'], ['conflict', 'send'], ['busy', 'send'], ['unconfirmed', 'edit']]) assert.equal(explain(code, op, {}), explain(code, op))
})

test('a name or design already saved is not reported as a change made elsewhere', () => {
  assert.match(explain('conflict', 'save'), /already in the library/)
  assert.match(explain('conflict', 'edit'), /name is taken/)
  assert.match(explain('conflict', 'keep'), /no room for another idea/)
  // Only those two can clash with a saved item, and only by conflict.
  for (const op of [undefined, 'send', 'delete', 'settings']) assert.equal(explain('conflict', op), explain('conflict'))
  assert.equal(explain('busy', 'save'), explain('busy'))
  assert.equal(explain(undefined, 'save'), explain())
})

test('changes run one at a time and a failure does not hold the next', async () => {
  let open = 0
  const order: unknown[] = []
  const ask = serial(async body => {
    assert.equal(open++, 0)
    await new Promise(resolve => setTimeout(resolve, 1))
    open -= 1
    order.push(body.op)
    if (body.op === 'b') throw new Error('busy')
    return body.op
  })
  const results = await Promise.allSettled(['a', 'b', 'c'].map(op => ask({ op })))
  assert.deepEqual(results.map(({ status }) => status), ['fulfilled', 'rejected', 'fulfilled'])
  assert.deepEqual(order, ['a', 'b', 'c'])
})

test('a change leaves at once, whatever is being read, and readings keep their order', async () => {
  const sent: unknown[] = []
  const ends: Record<string, () => void> = {}
  const ask = serial(body => {
    sent.push(body.op)
    return new Promise(resolve => ends[body.op as string] = () => resolve(body.op))
  })
  const order: unknown[] = []
  const asked = (op: string) => ask({ op }).then(op => order.push(op))
  const turn = () => new Promise(resolve => setTimeout(resolve, 0))
  for (const op of ['read', 'library', 'readings', 'ideas', 'send', 'save']) void asked(op)
  // Nobody has answered the first reading so far.
  await turn()
  assert.deepEqual(sent, ['read', 'send'])
  ends.send()
  await turn()
  assert.deepEqual(sent, ['read', 'send', 'save'], 'one change waits for another')
  ends.save()
  await turn()
  // What began before a change is answered before the first reading after it, so nothing old comes in later.
  void asked('saved')
  for (const op of ['read', 'library', 'readings', 'ideas', 'saved']) {
    await turn()
    assert.equal(sent.at(-1), op === 'read' ? 'save' : op)
    ends[op]()
  }
  await turn()
  assert.deepEqual(order, ['send', 'save', 'read', 'library', 'readings', 'ideas', 'saved'])
})

test('a reading waits for another screen, and a write never does', async () => {
  const sent: unknown[] = []
  const ask = serial(async body => {
    sent.push(body.op)
    if (sent.length < 3 || body.op === 'send') throw new Error('busy')
    return body.op
  }, now)
  assert.equal(await ask({ op: 'read' }), 'read')
  await assert.rejects(ask({ op: 'send' }), /busy/)
  assert.deepEqual(sent, ['read', 'read', 'read', 'send'])
})

test('settings keep to the gateway bounds and send only what changed', () => {
  const [auto] = read().autos
  assert.deepEqual(settingsChanges(auto, { ...auto.settings, ttl_minutes: 5, private: 1 }), { ttl_minutes: 5 })
  assert.deepEqual(settingsChanges(auto, { ...auto.settings, time_list: ['15:00', '07:30'] }), {})
  const fields: BoardField[] = [
    { key: 'time_list', label: 'Show at' },
    { key: 'low', label: 'Shortest', min: 1, max: 1440, unit: 'min', longest: 'high' },
    { key: 'high', label: 'Longest', min: 1, max: 1440, unit: 'min' },
    { key: 'min_stars', label: 'Lowest rating', min: 0, max: 5, unit: 'stars' },
    { key: 'should_expire', label: 'Leave' }, { key: 'from', label: 'From' },
  ]
  const good: Record<string, Setting> = { time_list: ['07:30', '15:00'], low: 1, high: 1440, min_stars: 0, should_expire: true, from: '22:00' }
  assert.equal(settingsProblem(fields, good), '')
  assert.equal(settingsProblem(fields, { ...good, low: 1440 }), '')
  const wrong: [Record<string, Setting>, string][] = [
    [{ low: NaN }, 'Shortest must be 1 to 1440'], [{ low: 0 }, 'Shortest must be 1 to 1440'], [{ high: 1.5 }, 'Longest must be 1 to 1440'],
    [{ min_stars: 6 }, 'Lowest rating must be 0 to 5'], [{ low: 9, high: 8 }, 'Shortest is over the longest'],
    [{ from: '' }, 'Each time must be set and different'], [{ time_list: [] }, 'Keep at least one time'], [{ time_list: [''] }, 'Each time must be set and different'],
    [{ time_list: ['07:30', '07:30'] }, 'Each time must be set and different'],
    [{ time_list: Array.from({ length: 13 }, (_, hour) => String(hour).padStart(2, '0') + ':00') }, 'Keep to 12 times'],
  ]
  for (const [patch, problem] of wrong) assert.equal(settingsProblem(fields, { ...good, ...patch }), problem)
})
