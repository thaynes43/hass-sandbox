import { mount, unmount } from 'svelte'
import Cameras from './Cameras.svelte'
import { documentVisibility, type CameraSource } from './camera-grid.ts'

export interface CamerasProps {
  /** At most nine are shown, in this order. */
  cameras: readonly CameraSource[]
  /** One JPEG still for one camera. The grid never opens a connection of its own. */
  load: (id: string) => Promise<Blob>
  /** Told the one expanded camera, and null when none is. */
  select: (id: string | null) => void
  /** Called when the view has been idle long enough to leave. */
  home: () => void
}

/**
 * Test hook (OP1195): mounts the nine-cell still grid under `target` over the
 * injected cameras and loader, and returns the function that removes it,
 * withdraws the selection and releases every object URL. It needs a DOM, so
 * the Node tests never call it.
 */
export function mountCameras(target: Element, props: CamerasProps): () => Promise<void> {
  const { cameras, load, select, home } = props
  const visibility = documentVisibility(target.ownerDocument)
  const component = mount(Cameras, { target, props: { cameras, load, select, home, visibility } })
  return () => unmount(component)
}
