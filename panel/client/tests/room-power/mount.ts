import { mount, unmount } from 'svelte'
import type { PanelSession } from '../../src/core/commands.ts'
import Power from './Power.svelte'

export interface PowerProps {
  session: PanelSession
  /** Action IDs this display may send. Nothing is enabled that is not listed. */
  capabilities: readonly string[]
  /** The room view the list reads. */
  viewId: string
}

/**
 * Test hook (OP1299): mounts the power list under `target` over the injected
 * session, and returns the function that removes it. It needs a DOM, so the
 * Node tests never import it.
 */
export function mountPower(target: Element, props: PowerProps): () => Promise<void> {
  const component = mount(Power, { target, props })
  return () => unmount(component)
}
