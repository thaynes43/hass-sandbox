import { finish, pressEpoch, timerRequest } from './card-actions.ts'
import { createTimerControls, type TimerControls } from './timer-actions.ts'
import type { TimerSlot } from './timer-view.ts'

/** The timers' buttons on this page. Home loads this with the first touch of one, and the sheet as it opens. */
export const timerControls = (epoch: number | undefined, onStop: (slot: TimerSlot) => void): TimerControls =>
  createTimerControls({ epoch, current: pressEpoch, request: timerRequest, finish, onStop })
