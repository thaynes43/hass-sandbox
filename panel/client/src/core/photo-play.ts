import type { Playback } from './photo-reel.ts'

/**
 * What still has to be asked after `next`. A turn pauses the frame, so it replaces all that waits.
 * Play or pause replaces only another one: a turn that waits still goes first.
 */
export function photoQueue(waiting: Playback[], next: Playback): Playback[] {
  return [...(next.op === 'pause' ? waiting.filter(({ op }) => op !== 'pause') : []), next]
}

/**
 * Asks the frame. True once it reports the change. The gateway checks this display again, so a
 * display that may no longer act (`admitted` answers undefined) does not even ask.
 */
export async function playPhoto(body: Playback, admitted: () => number | undefined): Promise<boolean> {
  for (let attempt = 0; attempt < 3; attempt++) {
    const epoch = admitted()
    if (epoch === undefined) return false
    const response = await fetch('./assets/photo-settings', {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Panel-Epoch': String(epoch) },
      mode: 'same-origin', redirect: 'error', cache: 'no-store', body: JSON.stringify(body),
      signal: globalThis.AbortSignal.timeout(9000),
    }).catch(() => null)
    // Another display is moving the frame. It answers within a moment.
    if (response?.status !== 429) return !!response?.ok
    await new Promise((resolve) => setTimeout(resolve, 1000))
  }
  return false
}

let waiting: Playback[] = []
let busy = false
const asking = new Set<(done: boolean) => void>()

/** Asks in turn. `answer` hears the outcome once nothing waits, so only the last press counts. */
export async function askPhoto(next: Playback, admitted: () => number | undefined, answer: (done: boolean) => void): Promise<void> {
  waiting = photoQueue(waiting, next)
  asking.add(answer)
  if (busy) return
  busy = true
  let done = false
  for (let body; (body = waiting.shift());) done = await playPhoto(body, admitted)
  busy = false
  for (const tell of asking) tell(done)
  asking.clear()
}
