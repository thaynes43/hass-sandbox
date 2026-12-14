import { mount, unmount } from 'svelte'
import TimerActions from './TimerActions.svelte'
import type { TimerSession } from './timer-actions.ts'

export interface TimerActionsProps {
  session: TimerSession
  /** Action IDs this display may send. A button whose action is not listed is never enabled. */
  capabilities: readonly string[]
}

/**
 * Test hook (OP1206): mounts the +1 min, Cancel and Stop controls of the three
 * kitchen timers under `target` over the injected session, and returns the
 * function that removes them. It needs a DOM, so the Node tests never import it.
 */
export function mountTimerActions(target: Element, props: TimerActionsProps): () => Promise<void> {
  const component = mount(TimerActions, { target, props })
  return () => unmount(component)
}
