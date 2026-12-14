import type { Model } from '../../src/core/protocol.ts'
import { ACTION_IDS } from './access-control.ts'

/** Made-up room model: a locked door and a closed garage. A missing key means that control is unavailable. */
export const SYNTHETIC_MODEL: Model = {
  lock: { state: 'locked' },
  garage: { state: 'closed' },
}

/** Every action enabled. A display with fewer rights passes a shorter list. */
export const ALL_CAPABILITIES: readonly string[] = Object.values(ACTION_IDS)
