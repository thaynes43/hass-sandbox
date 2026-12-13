import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { once } from 'node:events'
import { readFileSync } from 'node:fs'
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

test('shared Panel fixture correlates views, snapshots, epochs and lamp commands', () => {
  const wire = JSON.parse(readFileSync(new URL('../fixtures/panel-wire.json', import.meta.url)))
  assert.equal(wire.path, '/ws')
  const requests = wire.navigation.filter(({ type }) => ['hello', 'view'].includes(type))
  const snapshots = wire.navigation.filter(({ type }) => type === 'snapshot')
  assert.deepEqual(requests.map(({ viewId }) => viewId), fixture.views)
  assert.deepEqual(snapshots.map(({ requestId, viewId }) => ({ requestId, viewId })),
    requests.map(({ requestId, viewId }) => ({ requestId, viewId })))
  assert.equal(requests[0].version, 1)
  for (const [index, snapshot] of snapshots.entries()) {
    assert.equal(snapshot.epoch, index + 1)
    assert.equal(snapshot.seq, 0)
    assert.equal(snapshot.schemaVersion, 1)
    assert.deepEqual(snapshot.model, snapshot.viewId === 'rooms' ? {} : fixture.model)
  }
  const [stale, rejection, command, acceptance, diff, confirmation] = wire.command
  assert.equal(stale.epoch, snapshots.at(-2).epoch)
  assert.deepEqual(rejection, { type: 'result', requestId: stale.requestId, status: 'rejected' })
  assert.equal(command.epoch, snapshots.at(-1).epoch)
  assert.equal(command.actionId, fixture.actionId)
  assert.deepEqual(acceptance, { type: 'result', requestId: command.requestId, status: 'accepted' })
  assert.deepEqual(diff, { type: 'diff', epoch: command.epoch, seq: 1,
    changes: { lamp: { on: command.args.on } }, removed: [] })
  assert.deepEqual(confirmation, { type: 'result', requestId: command.requestId, status: 'confirmed' })
  assert.deepEqual(wire.liveness[2], { type: 'telemetry', metrics: { tapMs: 32 } })
  assert.deepEqual(wire.liveness[0], wire.liveness[1])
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
  const additions = change.event.c[fixture.entityId]['+']
  assert.equal(additions.s, 'on')
  assert.equal(additions.c, ack.result.context.id)
  assert.ok(Number.isFinite(additions.lc))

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
  // Keep the simulated outage active until the handshake actually fails.
  // A slow runner may take longer than the entire simulated outage.
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const linkReturn = mock.drop(100)
  assert.equal((await disconnected)[0], 1006)
  const rejected = new WebSocket(mock.url)
  assert.match((await once(rejected, 'error'))[0].message, /503/)
  t.mock.timers.tick(100)
  t.mock.timers.reset()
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
