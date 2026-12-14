// Built only by the isolated control test. The bridge moves JSON frames in memory.
import { mountAccessControls } from './access/mount.ts'
import { mountRoomControls } from './controls/mount.ts'
import { ACTION_IDS } from './controls/room-control.ts'
import { PanelSession } from '../src/core/session.ts'
import { MockNet, read } from './helpers.ts'
import '../src/styles/app.css'

const net = new MockNet()
let request = 0
const session = new PanelSession({
  connect: net.connect,
  initialViewId: 'rooms/kitchen',
  newRequestId: () => `control-${++request}`,
})
session.start()
net.last.open()
const unmount = document.body.dataset.suite === 'access'
  ? mountAccessControls(document.body, { session, capabilities: ['lock.set', 'garage.set'] })
  : mountRoomControls(document.body, { session, capabilities: Object.values(ACTION_IDS) })

Object.assign(window, {
  driver: {
    state: () => read(session.state),
    drain: () => net.last.sent.splice(0),
    receive: (frames: unknown[]) => frames.forEach(frame => net.last.push(frame)),
    deny: () => session.command('undeclared.set', { on: true }),
    stop: async () => {
      session.stop()
      await unmount()
    },
  },
})
