// Only the disconnected browser check imports this entry.
import { mountCameras } from './cameras/mount.ts'
import { mountFrame } from './frame/mount.ts'
import '../src/styles/app.css'

let peak = 0
const active = new Set<string>()
const create = URL.createObjectURL.bind(URL)
const revoke = URL.revokeObjectURL.bind(URL)
URL.createObjectURL = blob => {
  const url = create(blob)
  active.add(url)
  peak = Math.max(peak, active.size)
  return url
}
URL.revokeObjectURL = url => {
  active.delete(url)
  revoke(url)
}

const calls: [string, number][] = []
const selected: (string | null)[] = []
let busy = 0
let maxBusy = 0
let exits = 0

function start(frames: string[]) {
  const cameras = frames.map((_, i) => ({ id: 'feed' + i, label: 'Camera ' + (i + 1) }))
  const images = new Map(cameras.map(({ id }, i) => [id, new Blob([Uint8Array.from(atob(frames[i]), c => c.charCodeAt(0))], { type: 'image/jpeg' })]))
  const stop = mountCameras(document.body, {
    cameras,
    async load(id) {
      calls.push([id, Date.now()])
      maxBusy = Math.max(maxBusy, ++busy)
      await Promise.resolve()
      busy--
      const image = images.get(id)
      if (!image || (id === 'feed8' && calls.length <= 9)) throw new Error('Unavailable')
      return image
    },
    select: id => selected.push(id),
    home: () => exits++,
  })
  Object.assign(window, { stopGrid: stop })
}

Object.assign(window, {
  startGrid: start,
  audit: () => ({ calls, maxBusy, selected, exits, urls: active.size }),
})

function showPhotos(frames: string[], idle: boolean, corrupt: boolean) {
  peak = 0
  const ids = frames.map((_, i) => 'photo' + i)
  const requested: string[] = []
  let wakes = 0
  let taps = 0
  const home = document.createElement('button')
  home.dataset.testid = 'home-target'
  home.style.cssText = 'position:fixed;inset:0'
  home.onclick = () => taps++
  let closed: Promise<void> | undefined
  const stopPhotos = mountFrame(document.body, {
    ids,
    idle,
    async load(id) {
      requested.push(id)
      const bytes = corrupt && id === 'photo1' ? 'bad' : atob(frames[ids.indexOf(id)])
      return new Blob([Uint8Array.from(bytes, c => c.charCodeAt(0))], { type: 'image/jpeg' })
    },
    home: () => {
      wakes++
      closed = stopPhotos()
      document.body.append(home)
    },
  })
  Object.assign(window, {
    stopPhotos: async () => {
      await (closed ?? stopPhotos())
      home.remove()
    },
    photoAudit: () => ({ requested, wakes, taps, peak, urls: active.size }),
  })
}

Object.assign(window, { showPhotos })
