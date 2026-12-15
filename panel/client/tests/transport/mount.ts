import { mount, unmount } from 'svelte'
import Transport from './Transport.svelte'
import type { TransportSession } from './playback.ts'

export interface TransportProps {
  session: TransportSession
  /**
   * Action IDs this display may send: `<speaker>.playback` and `<speaker>.volume`, each on its own.
   * An action that is not listed is never sent, and with no volume action no volume control is shown.
   */
  capabilities: readonly string[]
}

/**
 * Test hook (OP1190): mounts the speaker selector, its play and pause control
 * and its volume steps (OP1225) under `target` over the injected session, and returns the function
 * that removes them. It needs a DOM, so the Node tests never import it.
 */
export function mountTransport(target: Element, props: TransportProps): () => Promise<void> {
  const component = mount(Transport, { target, props })
  return () => unmount(component)
}
