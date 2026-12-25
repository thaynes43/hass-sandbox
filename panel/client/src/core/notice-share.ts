import { give, tileRequest } from './card-actions.ts'
import { noticeTile } from './notice-tile.ts'

/** The one queue of this display. It lasts as long as the page, so a quick second tap waits for the first. */
export const share = noticeTile(async (body, epoch, given) => tileRequest('notice', epoch ?? -1, body, given), give)
