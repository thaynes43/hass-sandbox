import { mount, unmount } from 'svelte'
import type { PanelSession } from '../../src/core/commands.ts'
import Levels from './Levels.svelte'

export interface LevelsProps {
  session: PanelSession
  /** Action IDs this display may send. Nothing is enabled that is not listed. */
  capabilities: readonly string[]
  /** The room view the list reads. */
  viewId: string
}

/**
 * Test hook (OP1317): mounts the level list under `target` over the injected
 * session, and returns the function that removes it. It needs a DOM, so the
 * Node tests never import it.
 */
export function mountLevels(target: Element, props: LevelsProps): () => Promise<void> {
  const component = mount(Levels, { target, props })
  return () => unmount(component)
}
