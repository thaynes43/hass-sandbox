import type { Entry } from '../core/view-model.ts'

// One drawing for each kind of device, on a shared 24-unit grid. Filled silhouettes
// use evenodd for their open details. The drawings of single devices are in the
// gateway's room_icons.py and come with their rows.
const filledIcons = {
  bulb: 'M12 3a6 6 0 0 0-4.4 10.1A7.4 7.4 0 0 1 9.4 17h5.2a7.4 7.4 0 0 1 1.8-3.9A6 6 0 0 0 12 3ZM9.5 18.5h5v.75A1.75 1.75 0 0 1 12.75 21h-1.5a1.75 1.75 0 0 1-1.75-1.75Z',
  fan: 'M12 11c-4-3-3.5-8.5 1-8.5S17 7 13 11c4-1.5 9 1 7.3 5S13 16.5 12 13c-.5 4.5-5 7.5-8 4.5S5 11 11 12Z',
  door: 'M5 2.5h14v17h2v2H3v-2h2ZM14.5 10.5V13H16v-2.5Z',
  media: 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM12 5a1.25 1.25 0 1 0 0 2.5A1.25 1.25 0 0 0 12 5Zm0 5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9Zm0 2.5a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z',
  shades: 'M4 3h14a1 1 0 0 1 1 1v2H3V4a1 1 0 0 1 1-1ZM4 7.5h14V10H4Zm0 3.5h14v2.5H4Zm0 3.5h14V17H4Zm0 3.5h14v2.5H4ZM20.5 6H22v10h-1.5Zm.75 10a1.25 1.25 0 1 0 0 2.5 1.25 1.25 0 0 0 0-2.5Z',
} as const

const icons = {
  ...filledIcons,
  switch: 'M8 3h8a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm1 4h6v10H9Zm3 2v3',
  television: 'M4 5h16v12H4Zm4 16h8m-4-4v4',
  garage: 'M2 21V7l10-5 10 5v14M6 21V10h12v11M6 14h12M6 18h12',
  scene: 'm12 3 1.8 5.7L20 11l-6.2 2.3L12 19l-1.8-5.7L4 11l6.2-2.3ZM20 3v3m-1.5-1.5h3M4 17v4m-2-2h4',
  climate: 'M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0Zm3-6v10m6-12h3m-3 4h2',
  lock: 'M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5Zm7 5v2',
  sensor: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM6 6a8.5 8.5 0 0 0 0 12m12-12a8.5 8.5 0 0 1 0 12M3 3a13 13 0 0 0 0 18M21 3a13 13 0 0 1 0 18',
  bike: 'M5.5 12.5a4 4 0 1 0 0 8 4 4 0 0 0 0-8Zm13 0a4 4 0 1 0 0 8 4 4 0 0 0 0-8Zm-13 4L9 9h6.5l3 7.5M9 9l3.5 7.5h-7m7 0 3-7.5-1-3.5H18M7 6h4',
} as const

// Path data and nothing else: a filled drawing that the gateway chose from its own table.
const PATH = /^M[-0-9AHLMSVZachlmsv .,]{1,400}$/

/**
 * The icon for this device's place in the house. The gateway sends it by identity: a
 * drawing of its own, or the name of one of these. A device without a usable one gets
 * the icon for its kind: its name never picks a picture.
 */
export function deviceIcon({ kind, group, attributes, raw }: Entry): { name: string; path: string; filled: boolean } {
  const type = attributes.device_class
  const sent = raw?.icon
  if (typeof sent === 'string' && PATH.test(sent)) return { name: 'own', path: sent, filled: true }
  const name = typeof sent === 'string' && Object.hasOwn(icons, sent) ? sent as keyof typeof icons
    : kind === 'light' || group === 'lights' ? 'bulb'
    : kind === 'cover' ? type === 'garage' ? 'garage' : 'shades'
    : kind === 'media_player' ? type === 'tv' ? 'television' : 'media'
    : kind === 'fan' || kind === 'scene' || kind === 'switch' || kind === 'climate' || kind === 'lock' ? kind
    : group === 'doors' || type === 'door' ? 'door' : 'sensor'
  return { name, path: icons[name], filled: name in filledIcons }
}
