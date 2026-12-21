// Test entry only. The in-memory transport never connects to the network.
import { mount, unmount } from 'svelte'
import { PanelSession } from '../src/core/session.ts'
import { writable } from '../src/core/store.ts'
import { MockNet, read } from './helpers.ts'
import { ACCESS_VIEW_ID, type AccessKind } from './access/access-control.ts'
import Sheet from './access/Sheet.svelte'
import '../src/styles/app.css'
import '../src/styles/kitchen.css'

let session: PanelSession
let net: MockNet
let teardown: (() => void) | undefined
let next = 0
const grants = writable<readonly string[]>([])

function start(kind: AccessKind, capabilities: readonly string[]) {
  teardown?.()
  net = new MockNet()
  session = new PanelSession({
    connect: net.connect, initialViewId: ACCESS_VIEW_ID, newRequestId: () => 'access-' + ++next,
  })
  grants.set(capabilities)
  const sheet = mount(Sheet, { target: document.body, props: { session, kind, grants } })
  teardown = () => {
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
  stop: () => { teardown?.(); teardown = undefined },
} })
