import { mount, unmount } from 'svelte'
import Transport from './Transport.svelte'
import type { TransportSession } from './playback.ts'

export interface TransportProps {
  session: TransportSession
  /** Action IDs this display may send. A speaker whose action is not listed is never sent a command. */
  capabilities: readonly string[]
}

/**
 * Test hook (OP1190): mounts the speaker selector and its play and pause
 * control under `target` over the injected session, and returns the function
 * that removes them. It needs a DOM, so the Node tests never import it.
 */
export function mountTransport(target: Element, props: TransportProps): () => Promise<void> {
  const component = mount(Transport, { target, props })
  return () => unmount(component)
}
