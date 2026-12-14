import { mount, unmount } from 'svelte'
import Frame from './Frame.svelte'
import type { FrameOptions } from './frame.ts'

export type FrameProps = FrameOptions

/**
 * Test hook (OP1198): mounts the photo frame under `target` over the injected
 * loader, and returns the function that removes it and revokes every object
 * URL it made. It needs a DOM, so the Node tests never import it.
 */
export function mountFrame(target: Element, props: FrameProps): () => Promise<void> {
  const component = mount(Frame, { target, props })
  return () => unmount(component)
}
