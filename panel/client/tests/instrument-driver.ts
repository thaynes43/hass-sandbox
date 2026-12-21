// In-memory only. The test supplies the simulated upstream, including all observations.
import { mount, unmount } from 'svelte'
import { PanelSession } from '../src/core/session.ts'
import { writable } from '../src/core/store.ts'
import { MockNet, read } from './helpers.ts'
import { CLIMATE_VIEW_ID, type Zone } from './climate-actions/climate-actions.ts'
import { SHADES_VIEW_ID, type Unit } from './shades/shades.ts'
import Sheet from './instruments/Sheet.svelte'
import '../src/styles/app.css'
import '../src/styles/kitchen.css'

let session: PanelSession
let net: MockNet
let tearDown: (() => void) | undefined
const grants = writable<readonly string[]>([])
let next = 0

function start(kind: 'shade' | 'climate', target: Unit | Zone, capabilities: readonly string[], step: 1 | 0.5 = 1) {
  tearDown?.()
  net = new MockNet()
  session = new PanelSession({
    connect: net.connect,
    initialViewId: kind === 'shade' ? SHADES_VIEW_ID : CLIMATE_VIEW_ID,
    newRequestId: () => 'instrument-' + ++next,
  })
  grants.set(capabilities)
  const sheet = mount(Sheet, { target: document.body, props: { session, target, grants, step } })
  tearDown = () => {
    void unmount(sheet)
    session.stop()
  }
  session.start()
  net.last.open()
}

Object.assign(window, { driver: {
  start, drain: () => net.last.sent.splice(0), state: () => read(session.state),
  allow: (ids: readonly string[]) => grants.set(ids),
  receive: (frames: unknown[]) => frames.forEach(frame => net.last.push(frame)),
} })
