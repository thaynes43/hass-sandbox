// Built only by the isolated control test. The bridge moves JSON frames in memory.
import { mountClimateActions } from './climate-actions/mount.ts'
import { mountTimerActions } from './timer-actions/mount.ts'
import { mountShades } from './shades/mount.ts'
import { mountTransport } from './transport/mount.ts'
import { mountAccessControls } from './access/mount.ts'
import { mountRoomControls } from './controls/mount.ts'
import { ACTION_IDS } from './controls/room-control.ts'
import { PanelSession } from '../src/core/commands.ts'
import { MockNet, read } from './helpers.ts'
import '../src/styles/app.css'

const net = new MockNet()
let request = 0
const session = new PanelSession({
  connect: net.connect,
  initialViewId: ['timers', 'climate'].includes(document.body.dataset.suite ?? '') ? 'home' : 'rooms/kitchen',
  newRequestId: () => `control-${++request}`,
})
session.start()
net.last.open()
function mountSuite(suite: string | undefined) {
  if (suite === 'climate') return mountClimateActions(document.body, {
    session,
    capabilities: ['zone1.mode', 'zone1.set', 'zone2.mode', 'zone2.set'],
  })
  if (suite === 'timers') return mountTimerActions(document.body, {
    session,
    capabilities: [1, 2, 3].flatMap(slot => ['add', 'cancel', 'stop'].map(op => 'timer' + slot + '.' + op)),
  })
  if (suite === 'shades') return mountShades(document.body, {
    session,
    capabilities: [
      'kitchen.tilt', 'kitchen.open', 'kitchen.close',
      'dining.tilt', 'dining.open', 'dining.close', 'one.set', 'two.set',
    ],
  })
  if (suite === 'volume') return mountTransport(document.body, {
    session,
    capabilities: ['kitchen.volume', 'den.volume'],
  })
  if (suite === 'transport') return mountTransport(document.body, { session, capabilities: ['kitchen.playback', 'den.playback'] })
  if (suite === 'access') return mountAccessControls(document.body, { session, capabilities: ['lock.set', 'garage.set'] })
  return mountRoomControls(document.body, { session, capabilities: Object.values(ACTION_IDS) })
}
const unmount = mountSuite(document.body.dataset.suite)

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
