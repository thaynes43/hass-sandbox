import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import test from 'node:test'
import { WebSocket } from 'ws'
import { fixture, startMockHa } from './mock-ha.mjs'

function connect(url) {
  const socket = new WebSocket(url)
  const messages = []
  let listener
  socket.on('message', (data) => {
    messages.push(JSON.parse(data.toString()))
    listener?.()
  })
  return {
    socket,
    send: (message) => socket.send(JSON.stringify(message)),
    async next() {
      if (!messages.length) await new Promise((resolve) => { listener = resolve })
      listener = undefined
      return messages.shift()
    },
  }
}

async function login(url, token) {
  const client = connect(url)
  assert.equal((await client.next()).type, 'auth_required')
  client.send({ type: 'auth', access_token: token })
  assert.equal((await client.next()).type, 'auth_ok')
  return client
}

async function subscribe(client, id) {
  client.send({ id, type: 'subscribe_entities', entity_ids: [fixture.entityId] })
  assert.deepEqual(await client.next(), { id, type: 'result', success: true, result: null })
  return (await client.next()).event.a[fixture.entityId].s
}

test('requires explicit synthetic mode and identity', async () => {
  await assert.rejects(startMockHa({ token: randomUUID() }), /Explicit synthetic mode/)
  await assert.rejects(startMockHa({ synthetic: true }), /ephemeral synthetic identity/)
})

test('scoped HA authentication, changes, command confirmation and recovery', { timeout: 5000 }, async (t) => {
  const token = randomUUID()
  const mock = await startMockHa({ synthetic: true, token })
  t.after(() => mock.close())
  assert.equal(new URL(mock.url).hostname, '127.0.0.1')
  assert.equal(new URL(mock.url).pathname, '/api/websocket')

  const invalid = connect(mock.url)
  const invalidClose = once(invalid.socket, 'close')
  assert.equal((await invalid.next()).type, 'auth_required')
  invalid.send({ type: 'auth', access_token: randomUUID() })
  assert.equal((await invalid.next()).type, 'auth_invalid')
  assert.equal((await invalidClose)[0], 1008)

  let client = await login(mock.url, token)
  for (const [index, entity_ids] of [undefined, [], ['light.unlisted'], [fixture.entityId, 'light.unlisted']].entries()) {
    client.send({ id: index + 1, type: 'subscribe_entities', entity_ids })
    assert.equal((await client.next()).error.code, 'unauthorized')
  }
  assert.equal(await subscribe(client, 5), 'off')

  client.send({ id: 6, type: 'call_service', domain: 'light', service: 'turn_on', target: { entity_id: 'light.unlisted' } })
  assert.equal((await client.next()).error.code, 'unauthorized')
  client.send({ id: 7, type: 'call_service', domain: 'light', service: 'turn_on', target: { entity_id: fixture.entityId } })
  const ack = await client.next()
  const change = await client.next()
  assert.equal(ack.success, true)
  assert.equal(change.id, 5)
  assert.deepEqual(change.event.c[fixture.entityId]['+'], { s: 'on', c: ack.result.context })

  assert.equal(await mock.burst({ durationMs: 80 }), 4)
  for (const state of ['off', 'on', 'off', 'on']) {
    assert.equal((await client.next()).event.c[fixture.entityId]['+'].s, state)
  }
  client.send({ id: 8, type: 'unsubscribe_events', subscription: 5 })
  assert.equal((await client.next()).success, true)
  assert.equal(await mock.burst({ durationMs: 40 }), 2)
  client.send({ id: 9, type: 'ping' })
  assert.deepEqual(await client.next(), { id: 9, type: 'pong' })

  const disconnected = once(client.socket, 'close')
  const linkReturn = mock.drop(100)
  assert.equal((await disconnected)[0], 1006)
  const rejected = new WebSocket(mock.url)
  assert.match((await once(rejected, 'error'))[0].message, /503/)
  assert.ok(Number.isFinite(await linkReturn))
  client = await login(mock.url, token)
  assert.equal(await subscribe(client, 1), 'on')

  const restarted = once(client.socket, 'close')
  await mock.restart(20)
  assert.equal((await restarted)[0], 1012)
  client = await login(mock.url, token)
  assert.equal(await subscribe(client, 1), 'off')
  assert.deepEqual(mock.audit(), {
    subscriptions: Array.from({ length: 3 }, () => [fixture.entityId]),
    deniedSubscriptions: 4,
    serviceCalls: 1,
  })
})
