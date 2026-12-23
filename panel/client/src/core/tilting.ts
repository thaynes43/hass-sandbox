import { isModel } from './protocol.ts'
import type { Entry } from './view-model.ts'

const turns = new Set<string>()
/** The shade has tilt keys. It keeps their place while it does not answer. */
export function tilting({ key, raw }: Entry): boolean {
  if (isModel(raw?.details) && raw.details.tilting === true) turns.add(key)
  return turns.has(key)
}
