import type { Entry } from '../core/view-model.ts'

// Drawn on a shared 24-unit grid so different fixtures carry the same visual weight.
const icons = {
  bulb: 'M9 17h6m-5 3h4M12 3a6 6 0 0 0-4 10.5c.7.7 1 1.5 1 2.5h6c0-1 .3-1.8 1-2.5A6 6 0 0 0 12 3Z',
  ceiling: 'M5 8h14l2 5H3Zm7-5v5M7 17l-1 2m6-2v3m5-3 1 2',
  pendant: 'M12 2v6M8 8h8l4 8H4Zm2 8a2 2 0 0 0 4 0',
  chandelier: 'M12 2v6m-7 3v3a7 5 0 0 0 14 0v-3M12 8v12M3 7h4v4H3Zm7-3h4v4h-4Zm7 3h4v4h-4Z',
  floorLamp: 'M9 3h7l3 9H6Zm3 9v9m-4 0h8',
  lamp: 'M8 4h8l3 9H5Zm4 9v7m-4 0h8',
  strip: 'M4 7h16v5H4Zm2 9v2m4-2v2m4-2v2m4-2v2',
  wall: 'M5 4v16m0-9h6m-2-6h8l3 8H6Zm4 8v3',
  spot: 'm9 4 10 5-4 8-10-5Zm-1 9-3 6m-3 1h8m8-7 3 2m-3-5 3 1',
  night: 'M7 21v-6h10v6ZM9 15V9a3 3 0 0 1 6 0v6M9 4l-1-2m8 2 1-2M5 8H3m16 0h2',
  fan: 'M12 10V3h3c3 0 4 4 1 6l-2 2m0 2 6 3-1.5 2.6c-1.5 2.6-5.5 1.5-5.7-1.5L12 14m-2-1-6 3-1.5-2.6C3 10.8 6 8 8.7 9.4L11 11M12 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4Zm0 4v7m-3 0h6',
  switch: 'M8 3h8a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2Zm1 4h6v10H9Zm3 2v3',
  plug: 'M8 3v5m8-5v5M6 8h12v3a6 6 0 0 1-12 0Zm6 9v4',
  media: 'M6 3h12v18H6Zm6 8a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7Zm0-5h.01',
  television: 'M4 5h16v12H4Zm4 16h8m-4-4v4',
  shades: 'M4 3h16v4H4Zm1 4v14h14V7M5 11h14M5 15h14M5 19h14m3-12v9m0 0-1 2h2Z',
  garage: 'M2 21V7l10-5 10 5v14M6 21V10h12v11M6 14h12M6 18h12',
  scene: 'm12 3 1.8 5.7L20 11l-6.2 2.3L12 19l-1.8-5.7L4 11l6.2-2.3ZM20 3v3m-1.5-1.5h3M4 17v4m-2-2h4',
  climate: 'M9 14V5a3 3 0 0 1 6 0v9a5 5 0 1 1-6 0Zm3-6v10m6-12h3m-3 4h2',
  door: 'M5 21V3h14v18M5 21h14M14 12h.01',
  lock: 'M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5Zm7 5v2',
  sensor: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM6 6a8.5 8.5 0 0 0 0 12m12-12a8.5 8.5 0 0 1 0 12M3 3a13 13 0 0 0 0 18M21 3a13 13 0 0 1 0 18',
} as const

type DeviceIcon = keyof typeof icons

export function deviceIcon(entry: Entry): { name: DeviceIcon; path: string } {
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
  return { name, path: icons[name] }
}
