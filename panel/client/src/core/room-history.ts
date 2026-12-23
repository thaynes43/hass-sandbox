import type { Entry } from './view-model.ts'

/** The original room draws a graph for each power reading. */
export const graphed = ({ kind, attributes }: Entry) => kind === 'sensor' && /^k?W$/.test(String(attributes.unit_of_measurement))
/** HA keeps no history of these. */
export const followed = ({ kind }: Entry) => !/^(scene|button|calendar|camera|image)$/.test(kind)
