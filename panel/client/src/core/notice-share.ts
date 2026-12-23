import { tileEpoch, tileRequest } from './card-actions.ts'
import { noticeTile } from './notice-tile.ts'

/** The one queue of this display. It lasts as long as the page, so a quick second tap waits for the first. */
export const { show, play, clear } = noticeTile(async (body) => tileRequest('notice', tileEpoch() ?? -1, body))
