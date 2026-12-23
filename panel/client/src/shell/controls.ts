import { bindRoom, type DeviceControls } from '../core/device-controls.ts'
import type { Readable } from '../core/store.ts'
import { controlStore } from './control-store.ts'

const none: Readable<undefined> = {
  subscribe(run) {
    run(undefined)
    return () => {}
  },
}

// The viewer build never sends a command, so it leaves the command code out.
export const controls: Readable<DeviceControls | undefined> = import.meta.env.VITE_PANEL_CONTROLS === '1'
  ? controlStore((viewId, send) => bindRoom(viewId, send, true))
  : none
