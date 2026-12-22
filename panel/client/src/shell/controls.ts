import { bindRoom } from '../core/device-controls.ts'
import { controlStore } from './control-store.ts'

export const controls = controlStore((viewId, send) => bindRoom(viewId, send, true))
