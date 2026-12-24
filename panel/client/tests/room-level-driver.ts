// Offline only. The host moves protocol frames, never Home Assistant entity IDs.
import { mount } from 'svelte'
import { fromStore, writable } from 'svelte/store'
import { PanelSession } from '../src/core/commands.ts'
import { MockNet, read } from './helpers.ts'
import Levels from './room-level/Levels.svelte'
import '../src/styles/app.css'

declare global {
  interface Window {
    startRoom: string
    levels?: string[]
  }
}

const net = new MockNet()
const route = fromStore(writable(window.startRoom))
const grants = fromStore(writable(window.levels))
let request = 0
const session = new PanelSession({
  connect: net.connect,
  initialViewId: route.current,
  newRequestId: () => 'levels-' + ++request,
})
session.start()
net.last.open()
mount(Levels, {
  target: document.body,
  props: {
    session,
    get capabilities() { return grants.current },
    get viewId() { return route.current },
  },
})
Object.assign(window, {
  driver: {
    state: () => read(session.state),
    drain: () => net.last.sent.splice(0),
    receive: (frames: unknown[]) => frames.forEach(frame => net.last.push(frame)),
    visit: (view: string) => { route.current = view; session.setView(view) },
    allow: (ids: string[]) => { grants.current = ids },
    tryAction: (key: string) => session.command(key + '.level', { percent: 50 }),
  },
})
