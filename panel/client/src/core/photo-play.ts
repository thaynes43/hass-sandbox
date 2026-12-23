import type { Playback } from './photo-reel.ts'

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
