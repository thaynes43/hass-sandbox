import type { Entry } from '../core/view-model.ts'

// Shared 24-unit grid. Filled silhouettes use evenodd for their open details.
// Kitchen & Dining's are approved (OP1387): the other rooms' icons follow them.
const machine = 'M6 2.5h12A1.5 1.5 0 0 1 19.5 4v16a1.5 1.5 0 0 1-1.5 1.5H6A1.5 1.5 0 0 1 4.5 20V4A1.5 1.5 0 0 1 6 2.5Zm1 2V6h1.5V4.5Zm3 0V6h1.5V4.5Zm2 4a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11Z'
const filledIcons = {
  bulb: 'M12 3a6 6 0 0 0-4.4 10.1A7.4 7.4 0 0 1 9.4 17h5.2a7.4 7.4 0 0 1 1.8-3.9A6 6 0 0 0 12 3ZM9.5 18.5h5v.75A1.75 1.75 0 0 1 12.75 21h-1.5a1.75 1.75 0 0 1-1.75-1.75Z',
  bulbs: 'M12 4a5.5 5.5 0 0 0-3.4 9.8c.8.8 1.2 1.9 1.4 3.2h4c.2-1.3.6-2.4 1.4-3.2A5.5 5.5 0 0 0 12 4ZM10 18.5h4v1a1.5 1.5 0 0 1-1.5 1.5h-1a1.5 1.5 0 0 1-1.5-1.5ZM5.6 6.6A4.2 4.2 0 0 0 3 14c.5.6.8 1.6.9 2.5h4a7 7 0 0 0-.9-1.6 7 7 0 0 1-1.4-8.3Zm12.8 0A4.2 4.2 0 0 1 21 14c-.5.6-.8 1.6-.9 2.5h-4a7 7 0 0 1 .9-1.6 7 7 0 0 0 1.4-8.3Z',
  ceiling: 'M9 3h6v2H9ZM4 6h16a2 2 0 0 1 2 2v2H2V8a2 2 0 0 1 2-2ZM3 11h18a5 3 0 0 1-5 3H8a5 3 0 0 1-5-3ZM11 16h2v5h-2ZM6 15.5l1.8 1-2.2 3.7-1.7-1Zm12 0 2.1 3.7-1.7 1-2.2-3.7Z',
  pendant: 'M11.25 2h1.5v5h-1.5ZM9 7h6l5.4 8.1a1.2 1.2 0 0 1-1 1.9H4.6a1.2 1.2 0 0 1-1-1.9ZM10 18.5h4a2 2 0 0 1-4 0Z',
  chandelier: 'M11.25 2h1.5v3.5H20V10h-1.5V7h-5.75v3h-1.5V7H5.5v3H4V5.5h7.25ZM4 10h1.5l2 4.5H2Zm7.25 0h1.5l2 4.5h-5.5ZM18.5 10H20l2 4.5h-5.5ZM3.5 16H6a1.25 1.25 0 0 1-2.5 0Zm7.25 0h2.5a1.25 1.25 0 0 1-2.5 0ZM18 16h2.5a1.25 1.25 0 0 1-2.5 0Z',
  floorLamp: 'M9.7 3h4.6a1 1 0 0 1 1 .7L18 12H6l2.7-8.3a1 1 0 0 1 1-.7ZM11 13h2v7h3a1 1 0 0 1 0 2H8a1 1 0 0 1 0-2h3Z',
  lamp: 'M8.8 4h6.4a1 1 0 0 1 1 .7L19 13H5l2.8-8.3a1 1 0 0 1 1-.7ZM11 14h2v4.5h2.5a1.25 1.25 0 0 1 0 2.5h-7a1.25 1.25 0 0 1 0-2.5H11Z',
  strip: 'M4.5 6h15A1.5 1.5 0 0 1 21 7.5v4a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 11.5v-4A1.5 1.5 0 0 1 4.5 6ZM5 8v3h14V8ZM6 15h2v3H6Zm5 0h2v4h-2Zm5 0h2v3h-2Z',
  wall: 'M3 4h2v16H3ZM10.7 5h5.6a1 1 0 0 1 1 .7L20 14H7l2.7-8.3a1 1 0 0 1 1-.7ZM12 15h2v2H6v-2Z',
  spot: 'M4 10l8-4 4 8-8 4a2 2 0 0 1-2.7-.9l-2.2-4.4A2 2 0 0 1 4 10Zm9.3-4.7 1.8-.9 4 8-1.8.9ZM9 19l2-1v2h4v2H5v-2h4Zm8-13.5L18 2l1.8.6-1 3.5Zm2.1 1.6 3-1.5.8 1.8-3 1.5Z',
  night: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z',
  iris: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Zm0 2a7 7 0 1 1 0 14 7 7 0 0 1 0-14Zm0 2a5 5 0 1 0 0 10 5 5 0 0 0 0-10Z',
  fan: 'M12 11c-4-3-3.5-8.5 1-8.5S17 7 13 11c4-1.5 9 1 7.3 5S13 16.5 12 13c-.5 4.5-5 7.5-8 4.5S5 11 11 12Z',
  fanLight: 'M11.25 2h1.5v4.5h-1.5ZM2.5 9.5c3-2.3 6.5-2.3 9.5-1 3-1.3 6.5-1.3 9.5 1-3 2-6.5 2.3-9.5 1.5-3 .8-6.5.5-9.5-1.5ZM8 13h8a4 4 0 0 1-8 0ZM11.25 19h1.5v2.5h-1.5ZM6.5 17.5l1.3.8-1.3 2.2-1.3-.8ZM17.5 17.5l1.3 2.2-1.3.8-1.3-2.2Z',
  lantern: 'M11 1.5h2v2.2L18.5 8h-13L11 3.7ZM7 9h10l-1.2 9.5H8.2Zm4 2.5v4h2v-4ZM9.5 20h5v1.5h-5Z',
  motion: 'M12.5 2.5a2 2 0 1 0 0 4 2 2 0 0 0 0-4ZM10 7.5h3.5l1.7 3 3 1.2-.7 1.8-3.7-1.5-.7-1.2-.7 3.2 2.3 2.5V21.5h-2v-4.2l-2.9-2.9-.9 3.6-4.1 3.2-1.2-1.6 3.5-2.7 1.5-6.7-1.3.7V13.5H5.3V9.7Z',
  mirror: 'M7 2.5h10A1.5 1.5 0 0 1 18.5 4v13a1.5 1.5 0 0 1-1.5 1.5H7A1.5 1.5 0 0 1 5.5 17V4A1.5 1.5 0 0 1 7 2.5ZM8 20h8v1.5H8ZM8.5 10.5l5-5 1.1 1.1-5 5Zm0 4.5 7-7 1.1 1.1-7 7Z',
  shower: 'M4 6.5a4.5 4.5 0 0 1 9 0V8h-2V6.5a2.5 2.5 0 0 0-5 0V21H4ZM6.5 13a5.5 5.5 0 0 1 11 0Zm1 2H9v2H7.5Zm3.75 0h1.5v2h-1.5ZM15 15h1.5v2H15Zm-7.5 4H9v2H7.5Zm3.75 0h1.5v2h-1.5ZM15 19h1.5v2H15Z',
  stairs: 'M21 4v16.5H3V16h4.5v-4H12V8h4.5V4Z',
  books: 'M3 19.5h18v2H3ZM4.5 7h4v11.5h-4Zm5-3.5h3.5v15H9.5ZM14 8l3.4-.9 2.9 10.8-3.4.9Z',
  roll: 'M8 3.5h8.5c2.2 0 4 2.9 4 6.5v10.5h-9v-5.3A3.8 3.8 0 0 1 8 16.5c-2.2 0-4-2.9-4-6.5s1.8-6.5 4-6.5ZM8 8c-.7 0-1.2.9-1.2 2s.5 2 1.2 2 1.2-.9 1.2-2S8.7 8 8 8Z',
  hanger: 'M12 3a3.3 3.3 0 0 1 1 6.4v.7l8.3 5.9a1.5 1.5 0 0 1-.9 2.7H3.6a1.5 1.5 0 0 1-.9-2.7L11 10.1V7.7h1a1.3 1.3 0 1 0-1.3-1.4h-2A3.3 3.3 0 0 1 12 3Zm0 8.8-6.8 4.9h13.6Z',
  flower: 'M7 2.5 9.5 5 12 2l2.5 3L17 2.5v6c0 2.8-1.7 4.9-4 5.4V17c1.2-1.4 3-2 5.5-2 0 3.3-2.2 5.5-5.5 5.5V22h-2v-1.5c-3.3 0-5.5-2.2-5.5-5.5 2.5 0 4.3.6 5.5 2v-3.1c-2.3-.5-4-2.6-4-5.4Z',
  bricks: 'M3 5h8v4H3Zm9 0h9v4h-9ZM3 10h4v4H3Zm5 0h8v4H8Zm9 0h4v4h-4ZM3 15h8v4H3Zm9 0h9v4h-9Z',
  door: 'M5 2.5h14v17h2v2H3v-2h2ZM14.5 10.5V13H16v-2.5Z',
  sliding: 'M3 3.5h8.25v17H3Zm9.75 0H21v17h-8.25ZM8.5 10.5v3H10v-3Zm5.5 0v3h1.5v-3Z',
  washer: machine + 'M8 14c1.5-1.2 2.7-.5 4 0s2.7.7 4-.5a4 4 0 0 1-8 .5Z',
  dryer: machine + 'M9 17c-1.4-2.3 1-3.2 0-6h1.7c1.2 2.8-1.2 3.7 0 6Zm3.6 0c-1.4-2.3 1-3.2 0-6h1.7c1.2 2.8-1.2 3.7 0 6Z',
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

type DeviceIcon = keyof typeof icons

/**
 * The icon for this device's place in the house. The gateway sends it by identity.
 * A device with no icon of its own gets the one for its kind: its name never picks a picture.
 */
export function deviceIcon({ kind, group, attributes, raw }: Entry): { name: DeviceIcon; path: string; filled: boolean } {
  const type = attributes.device_class
  const chosen = raw?.icon
  const name: DeviceIcon = typeof chosen === 'string' && Object.hasOwn(icons, chosen) ? chosen as DeviceIcon
    : kind === 'light' || group === 'lights' ? 'bulb'
    : kind === 'cover' ? type === 'garage' ? 'garage' : 'shades'
    : kind === 'media_player' ? type === 'tv' ? 'television' : 'media'
    : kind === 'fan' || kind === 'scene' || kind === 'switch' || kind === 'climate' || kind === 'lock' ? kind
    : group === 'doors' || type === 'door' ? 'door' : 'sensor'
  return { name, path: icons[name], filled: name in filledIcons }
}
