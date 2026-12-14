import { mount, unmount } from 'svelte'
import AccessControls from './AccessControls.svelte'
import type { AccessSession } from './access-control.ts'

export interface AccessControlsProps {
  session: AccessSession
  /** Action IDs this display may send. Nothing is enabled that is not listed. */
  capabilities: readonly string[]
  viewId?: string
}

/**
 * Test hook (OP1184): mounts one lock and one garage door control under
 * `target` over the injected session, and returns the function that removes
 * them. It needs a DOM, so the Node tests never import it.
 */
export function mountAccessControls(target: Element, props: AccessControlsProps): () => Promise<void> {
  const component = mount(AccessControls, { target, props })
  return () => unmount(component)
}
