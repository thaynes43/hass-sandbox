import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { compile } from 'svelte/compiler'
import { render } from 'svelte/server'
import { mayAct } from '../src/core/music-sheet.ts'
import type { SessionState } from '../src/core/session.ts'
import type { Writable } from '../src/core/store.ts'
import type { Entry } from '../src/core/view-model.ts'

// The Music sheet of the controls build, which every browser in the house loads. The speaker is made up.
// The runtime and the cover are stand-ins, so rendering opens no session.
registerHooks({
  load(url, context, next) {
    const { pathname } = new URL(url)
    const module = (source: string) => ({ format: 'module' as const, shortCircuit: true, source })
    if (pathname.endsWith('/shell/runtime.ts')) {
      return module(`import { writable } from '${new URL('../src/core/store.ts', import.meta.url).href}'
        export const session = { state: writable(null) }
        export const [detail, assistant, themeOpen, foreground] = [null, null, false, true].map(writable)
        export const arrange = writable({ on: false })
        export const route = writable({ kind: 'home', viewId: 'home' })`)
    }
    if (!pathname.endsWith('.svelte')) return next(url, context)
    const source = /\/(Photo|DeviceActions)\.svelte$/.test(pathname) ? '<i></i>'
      : readFileSync(fileURLToPath(url), 'utf8').replaceAll('import.meta.env.VITE_PANEL_CONTROLS', "'1'")
    return module(compile(source, { filename: pathname, generate: 'server' }).js.code)
  },
})
Object.assign(globalThis, { window: { location: { origin: 'https://panel.test' } } })

const speaker: Entry = {
  key: 'item_' + 'a'.repeat(24), label: 'Made-up speaker', group: 'music', kind: 'media_player', state: 'playing',
  attributes: { media_title: 'Paper Sails', media_artist: 'Test Artist', volume_level: 0.4 },
}
const live = {
  phase: 'live', requestedViewId: 'home', viewId: 'home', epoch: 1, available: true, stale: false, denied: false,
} as SessionState
const wall = { ...live, grants: ['item.play'] }
const away: [string, SessionState][] = [
  ['reconnecting', { ...live, phase: 'offline', stale: true, epoch: null }],
  ['asking again', { ...live, phase: 'syncing' }],
  ['without Home Assistant', { ...live, available: false }],
]

async function sheet(state: SessionState, acts?: boolean) {
  const { detail, session } = await import('../src/shell/runtime.ts')
  const { default: NowPlaying } = await import('../src/views/NowPlaying.svelte')
  ;(session.state as Writable<SessionState>).set(state)
  detail.set({ title: 'Music', group: 'music', acts })
  const { body } = render(NowPlaying, { props: { entry: speaker } })
  for (const text of ['Made-up speaker', 'Paper Sails', 'Test Artist']) assert.ok(body.includes(text), text)
  return {
    keys: [...body.matchAll(/data-testid="music-(previous|toggle|next|mute)"/g)].map(([, name]) => name),
    slider: body.includes('data-testid="volume-slider"'),
    // The figure stands above the slider and is hidden beside it.
    figure: />Volume<\/span> 40%/.test(body),
    buttons: body.match(/<button/g)?.length ?? 0,
    grey: body.match(/<button[^>]* disabled/g)?.length ?? 0,
  }
}

test('a display without grants reads the Music sheet and is offered nothing to press', async () => {
  const plain = { keys: [], slider: false, figure: true, buttons: 0, grey: 0 }
  assert.deepEqual(await sheet(live, false), plain)
  assert.deepEqual(await sheet({ ...live, grants: [] }, false), plain)
  assert.deepEqual(await sheet(live, true), plain, 'an answer without grants outweighs what the card knew')
  for (const [name, state] of away) assert.deepEqual(await sheet(state, false), plain, name)
})

test('a display with grants has every key, and keeps them grey while the connection is away', async () => {
  const keys = ['previous', 'toggle', 'next', 'mute']
  for (const [name, state] of [['live', wall], ...away] as [string, SessionState][]) {
    const { keys: drawn, slider, grey } = await sheet(state, true)
    // The first reading has not come, or cannot: nothing looks as if it could be sent.
    assert.deepEqual([drawn, slider, grey], [keys, true, keys.length], name)
  }
})

test('the last good answer about the grants holds until the next one', () => {
  for (const [name, state] of away) for (const before of [true, false]) assert.equal(mayAct(state, before), before, name)
  assert.equal(mayAct({ ...wall, viewId: 'rooms/kitchen-dining' }, false), false, 'a room says nothing about Home')
  assert.equal(mayAct(wall, false), true)
  assert.equal(mayAct(live, true), false)
  assert.equal(mayAct({ ...live, grants: [] }, true), false)
  assert.equal(mayAct(away[0][1]), false, 'nobody has said yet')
})
