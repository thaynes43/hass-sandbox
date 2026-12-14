import { mount, unmount } from 'svelte'
import Shades from './Shades.svelte'
import type { ShadeSession } from './shades.ts'

export interface ShadesProps {
  session: ShadeSession
  /** Action IDs this display may send. A button whose action is not listed is never enabled. */
  capabilities: readonly string[]
}

/**
 * Test hook (OP1201): mounts the Kitchen and Dining shade scenes and the two
 * single Dining shades under `target` over the injected session, and returns
 * the function that removes them. It needs a DOM, so the Node tests never import it.
 */
export function mountShades(target: Element, props: ShadesProps): () => Promise<void> {
  const component = mount(Shades, { target, props })
  return () => unmount(component)
}
