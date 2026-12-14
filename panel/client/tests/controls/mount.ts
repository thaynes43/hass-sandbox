import { mount, unmount } from 'svelte'
import RoomControls from './RoomControls.svelte'
import type { ControlSession } from './room-control.ts'

export interface RoomControlsProps {
  session: ControlSession
  /** Action IDs this display may send. Nothing is enabled that is not listed. */
  capabilities: readonly string[]
  viewId?: string
}

/**
 * Test hook (OP1178): mounts one light, switch, fan and scene control under
 * `target` over the injected session, and returns the function that removes
 * them. It needs a DOM, so the Node tests never import it. Pair it with
 * `SyntheticGateway` from `./synthetic.ts` for a mount with no network.
 */
export function mountRoomControls(target: Element, props: RoomControlsProps): () => Promise<void> {
  const component = mount(RoomControls, { target, props })
  return () => unmount(component)
}
