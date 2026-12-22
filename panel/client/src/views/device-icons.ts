import type { Entry } from '../core/view-model.ts'

// Shared 24-unit grid. Filled silhouettes use evenodd for their open details.
const filledIcons = {
  bulb: 'M12 3a6 6 0 0 0-4.4 10.1A7.4 7.4 0 0 1 9.4 17h5.2a7.4 7.4 0 0 1 1.8-3.9A6 6 0 0 0 12 3ZM9.5 18.5h5v.75A1.75 1.75 0 0 1 12.75 21h-1.5a1.75 1.75 0 0 1-1.75-1.75Z',
  ceiling: 'M9 3h6v2H9ZM4 6h16a2 2 0 0 1 2 2v2H2V8a2 2 0 0 1 2-2ZM3 11h18a5 3 0 0 1-5 3H8a5 3 0 0 1-5-3ZM11 16h2v5h-2ZM6 15.5l1.8 1-2.2 3.7-1.7-1Zm12 0 2.1 3.7-1.7 1-2.2-3.7Z',
  pendant: 'M11.25 2h1.5v5h-1.5ZM9 7h6l5.4 8.1a1.2 1.2 0 0 1-1 1.9H4.6a1.2 1.2 0 0 1-1-1.9ZM10 18.5h4a2 2 0 0 1-4 0Z',
  chandelier: 'M11.25 2h1.5v3h-1.5ZM10 7a2 2 0 0 1 4 0v3h-4ZM3 9a2 2 0 0 1 4 0v3H3Zm14 0a2 2 0 0 1 4 0v3h-4ZM4 13h2v2a4 3 0 0 0 5 3v-6h2v6a4 3 0 0 0 5-3v-2h2v2c0 3-3 5-7 5v1h-2v-1c-4 0-7-2-7-5Z',
  floorLamp: 'M9.7 3h4.6a1 1 0 0 1 1 .7L18 12H6l2.7-8.3a1 1 0 0 1 1-.7ZM11 13h2v7h3a1 1 0 0 1 0 2H8a1 1 0 0 1 0-2h3Z',
  lamp: 'M8.8 4h6.4a1 1 0 0 1 1 .7L19 13H5l2.8-8.3a1 1 0 0 1 1-.7ZM11 14h2v4.5h2.5a1.25 1.25 0 0 1 0 2.5h-7a1.25 1.25 0 0 1 0-2.5H11Z',
  strip: 'M4.5 6h15A1.5 1.5 0 0 1 21 7.5v4a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 11.5v-4A1.5 1.5 0 0 1 4.5 6ZM5 8v3h14V8ZM6 15h2v3H6Zm5 0h2v4h-2Zm5 0h2v3h-2Z',
  wall: 'M3 4h2v16H3ZM10.7 5h5.6a1 1 0 0 1 1 .7L20 14H7l2.7-8.3a1 1 0 0 1 1-.7ZM12 15h2v2H6v-2Z',
  spot: 'M4 10l8-4 4 8-8 4a2 2 0 0 1-2.7-.9l-2.2-4.4A2 2 0 0 1 4 10Zm9.3-4.7 1.8-.9 4 8-1.8.9ZM9 19l2-1v2h4v2H5v-2h4Zm8-13.5L18 2l1.8.6-1 3.5Zm2.1 1.6 3-1.5.8 1.8-3 1.5Z',
  night: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8Z',
  media: 'M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2ZM12 5a1.25 1.25 0 1 0 0 2.5A1.25 1.25 0 0 0 12 5Zm0 5a4.5 4.5 0 1 0 0 9 4.5 4.5 0 0 0 0-9Zm0 2.5a2 2 0 1 0 0 4 2 2 0 0 0 0-4Z',
  shades: 'M4 3h14a1 1 0 0 1 1 1v2H3V4a1 1 0 0 1 1-1ZM4 7.5h14V10H4Zm0 3.5h14v2.5H4Zm0 3.5h14V17H4Zm0 3.5h14v2.5H4ZM20.5 6H22v10h-1.5Zm.75 10a1.25 1.25 0 1 0 0 2.5 1.25 1.25 0 0 0 0-2.5Z',
} as const

const icons = {
  ...filledIcons,
  fan: 'M12 10V3h3c3 0 4 4 1 6l-2 2m0 2 6 3-1.5 2.6c-1.5 2.6-5.5 1.5-5.7-1.5L12 14m-2-1-6 3-1.5-2.6C3 10.8 6 8 8.7 9.4L11 11M12 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm0 4v7m-3 0h6',
  switch: 'M8 3h8a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm1 4h6v10H9Zm3 2v3',
  plug: 'M8 3v5m8-5v5M6 8h12v3a6 6 0 0 1-12 0Zm6 9v4',
  television: 'M4 5h16v12H4Zm4 16h8m-4-4v4',
  garage: 'M2 21V7l10-5 10 5v14M6 21V10h12v11M6 14h12M6 18h12',
  scene: 'm12 3 1.8 5.7L20 11l-6.2 2.3L12 19l-1.8-5.7L4 11l6.2-2.3ZM20 3v3m-1.5-1.5h3M4 17v4m-2-2h4',
  climate: 'M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0Zm3-6v10m6-12h3m-3 4h2',
  door: 'M5 21V3h14v18M5 21h14M14 12h.01',
  lock: 'M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5Zm7 5v2',
  sensor: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM6 6a8.5 8.5 0 0 0 0 12m12-12a8.5 8.5 0 0 1 0 12M3 3a13 13 0 0 0 0 18M21 3a13 13 0 0 1 0 18',
} as const

type DeviceIcon = keyof typeof icons

export function deviceIcon(entry: Entry): { name: DeviceIcon; path: string; filled: boolean } {
  const label = entry.label.toLowerCase()
  let name: DeviceIcon = 'sensor'
  if (entry.kind === 'light' || entry.group === 'lights') {
    name = /floor/.test(label) ? 'floorLamp'
      : /chandelier|dining main/.test(label) ? 'chandelier'
      : /lamp|bedside/.test(label) ? 'lamp'
      : /under.?cabinet|cove|strip|accent/.test(label) ? 'strip'
      : /spot|flood/.test(label) ? 'spot'
      : /night/.test(label) ? 'night'
      : /island|pendant/.test(label) ? 'pendant'
      : /sconce|wall/.test(label) ? 'wall'
      : /ceiling|main|recessed|can light/.test(label) ? 'ceiling'
      : 'bulb'
  } else if (entry.kind === 'fan' || entry.group === 'fans') name = 'fan'
  else if (entry.kind === 'cover' || entry.group === 'covers') name = entry.attributes.device_class === 'garage' ? 'garage' : 'shades'
  else if (entry.kind === 'scene' || entry.group === 'scenes') name = 'scene'
  else if (entry.kind === 'switch' || entry.group === 'switches') name = /outlet|plug/.test(label) ? 'plug' : 'switch'
  else if (entry.kind === 'media_player' || entry.group === 'media') name = /\btv\b|television|display/.test(label) ? 'television' : 'media'
  else if (entry.kind === 'climate' || entry.group === 'climate') name = 'climate'
  else if (entry.kind === 'lock') name = 'lock'
  else if (entry.group === 'doors' || entry.attributes.device_class === 'door') name = 'door'
  return { name, path: icons[name], filled: name in filledIcons }
}
