// Only the test runner supplies transport and grants. No production route reaches this driver.
import { mount } from 'svelte'
import { fromStore, writable } from 'svelte/store'
import { bindRoom } from '../src/core/device-controls.ts'
import { readView, type EntryCache } from '../src/core/view-model.ts'
import { PanelSession } from '../src/core/session.ts'
import { detail } from '../src/shell/runtime.ts'
import { MockNet, read } from './helpers.ts'
import Devices from './Devices.svelte'
import '../src/styles/app.css'
import '../src/styles/kitchen.css'

const net = new MockNet()
let active = window.startRoom
let granted = window.levels
let request = 0
const session = new PanelSession({
  connect: net.connect,
  initialViewId: active,
  newRequestId: () => 'devices-' + ++request,
})
const bind = () => bindRoom(active, (id, args) => session.command(id, args))
let room = bind()
const cache: EntryCache = new WeakMap()
function project(state = read(session.state)) {
  const entries = readView(state.viewId, state.model, cache).entries
  return { entries: active === state.viewId ? entries : [], controls: room.update(state, entries, granted) }
}
const data = fromStore(writable(project()))
session.state.subscribe(state => { data.current = project(state) })
session.start()
net.last.open()
mount(Devices, {
  target: document.body,
  props: {
    get entries() { return data.current.entries },
    get controls() { return data.current.controls },
  },
})
Object.assign(window, {
  driver: {
    state: () => read(session.state),
    drain: () => net.last.sent.splice(0),
    receive: (frames: unknown[]) => frames.forEach(frame => net.last.push(frame)),
    visit(view: string) {
      detail.set(null)
      room.clear()
      active = view
      room = bind()
      session.setView(view)
      data.current = project()
    },
    allow(ids: string[]) {
      granted = ids
      data.current = project()
    },
  },
})
