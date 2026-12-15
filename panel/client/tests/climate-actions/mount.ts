import { mount, unmount } from 'svelte'
import ClimateActions from './ClimateActions.svelte'
import type { ClimateSession } from './climate-actions.ts'

export interface ClimateActionsProps {
  session: ClimateSession
  /** Action IDs this display may send. A button whose action is not listed is never enabled. */
  capabilities: readonly string[]
}

/**
 * Test hook (OP1221): mounts the mode and setpoint controls of the two
 * thermostat zones under `target` over the injected session, and returns the
 * function that removes them. It needs a DOM, so the Node tests never import it.
 */
export function mountClimateActions(target: Element, props: ClimateActionsProps): () => Promise<void> {
  const component = mount(ClimateActions, { target, props })
  return () => unmount(component)
}
