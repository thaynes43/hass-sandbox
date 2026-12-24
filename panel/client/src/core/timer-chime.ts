import type { StorageLike } from './layout.ts'
import type { SessionState } from './session.ts'
import { bannerText } from './status.ts'
import { writable, type Readable } from './store.ts'
import { timerBoard } from './timer-view.ts'
import type { ViewData } from './view-model.ts'

/**
 * The kitchen timer chime. The kitchen's own display has it from the start: the
 * gateway names that display, so it rings after its storage was cleared too. On
 * any other screen someone turns it on. What is chosen here is kept per browser.
 * The browser decides whether sound may play: until it does, the status says so
 * and the next touch anywhere tries again.
 */
export const CHIME_KEY = 'panel.timer-chime.v1'
/** One ring sounds for at most this long, as on the kitchen card. */
export const MAX_RING_MS = 600_000
/** Silence chosen on a display that chimes from the start. A kept `off` may be older than that. */
const MUTE = 'mute'
const VOLUME = 0.6
const NOTES = [1046.5, 1318.51, 1567.98]
const PARTIALS = [[1, 0.6], [2, 0.18], [3.01, 0.07]]
const TOUCHES = ['pointerup', 'touchend', 'keydown'] as const

export type ChimeStatus = 'off' | 'on' | 'blocked' | 'unsupported'
export interface Chime {
  readonly status: Readable<ChimeStatus>
  /** Turns the sound on or off, or tries again while it is blocked. Call it from a tap. */
  tap(): void
  /** A Stop tap cuts off the current sound. Only a live reading ends the alarm. */
  quiet(slot: number): void
  /** Whether this display chimes until someone turns that off. */
  byDefault(on: boolean): void
  /** The rings sounding now, or null while that is not known: then it is silent. */
  rings(keys: readonly string[] | null): void
}
export interface ChimeOptions {
  /** A new audio context, or null where there is none. */
  audio: () => AudioContext | null
  storage: StorageLike | null
  /** Where the next touch is heard while sound is blocked. */
  touches: Pick<EventTarget, 'addEventListener' | 'removeEventListener'>
  now?: () => number
}

/** A soft C6-E6-G6 bell, about 1.8 s: the kitchen card's own. */
function bell(context: AudioContext): GainNode {
  const master = context.createGain()
  master.gain.value = VOLUME
  master.connect(context.destination)
  NOTES.forEach((note, index) => {
    const at = context.currentTime + 0.03 + index * 0.22
    for (const [times, level] of PARTIALS) {
      const tone = context.createOscillator()
      const gain = context.createGain()
      tone.type = 'sine'
      tone.frequency.value = note * times
      gain.gain.setValueAtTime(0.0001, at)
      gain.gain.exponentialRampToValueAtTime(level, at + 0.008)
      gain.gain.exponentialRampToValueAtTime(0.0001, at + 1.4)
      tone.connect(gain)
      gain.connect(master)
      tone.start(at)
      tone.stop(at + 1.45)
    }
  })
  return master
}

export function createChime({ audio, storage, touches, now = Date.now }: ChimeOptions): Chime {
  let kept: string | null = null
  try {
    kept = storage?.getItem(CHIME_KEY) ?? null
  } catch { /* Without storage the choice lasts until the page is loaded again. */ }
  let preset = false
  let wanted = kept === 'on'
  let context: AudioContext | null = null
  let missing = false
  let known: readonly string[] | null = null
  const since = new Map<string, number>()
  let timer: ReturnType<typeof setTimeout> | null = null
  let sample = false
  let listening = false
  let opened = -Infinity
  const status = writable<ChimeStatus>('off')

  const audible = () => wanted && context?.state === 'running'
  const due = () => known?.some((key) => now() - (since.get(key) ?? now()) < MAX_RING_MS) ?? false
  let playing: GainNode | null = null
  const cut = () => {
    playing?.disconnect()
    playing = null
  }
  const hush = () => {
    cut()
    if (timer) clearTimeout(timer)
    timer = null
  }
  function beat(): void {
    timer = null
    if (!audible() || !context || !due()) return
    sample = false
    cut()
    playing = bell(context)
    timer = setTimeout(beat, 5000)
  }
  function listen(on: boolean): void {
    if (on === listening) return
    listening = on
    for (const touch of TOUCHES) {
      if (on) touches.addEventListener(touch, unlock, { capture: true, passive: true })
      else touches.removeEventListener(touch, unlock, { capture: true })
    }
  }
  function settle(): void {
    const next: ChimeStatus = missing ? 'unsupported' : !wanted ? 'off' : audible() ? 'on' : 'blocked'
    listen(next === 'blocked')
    if (next === 'on' && status.get() === 'blocked') opened = now()
    if (status.get() !== next) status.set(next)
    if (next !== 'on') hush()
    else if (!timer) beat()
    // Someone just turned it on: one bell says it works.
    if (next === 'on' && sample && context) {
      sample = false
      cut()
      playing = bell(context)
    }
  }
  function unlock(): void {
    if (!wanted) return
    if (!context) {
      context = audio()
      missing = context === null
      context?.addEventListener('statechange', settle)
    }
    if (context && context.state !== 'running') context.resume().then(settle, settle)
    settle()
  }

  // A kitchen screen may play without a touch, so a kept choice is tried at once.
  unlock()
  return {
    status,
    tap() {
      // The touch behind this tap may already have unblocked the sound: do not turn it off again.
      if (status.get() === 'on' && now() - opened < 1000) return
      if (status.get() === 'on') {
        wanted = false
        sample = false
        void context?.suspend().catch(() => {})
      } else {
        wanted = true
        sample = !due()
      }
      kept = wanted ? 'on' : preset ? MUTE : 'off'
      try {
        storage?.setItem(CHIME_KEY, kept)
      } catch { /* As above. */ }
      unlock()
      settle()
    },
    byDefault(on) {
      preset = on
      const next = kept === 'on' || (on && kept !== MUTE)
      if (next === wanted) return
      wanted = next
      if (!next) void context?.suspend().catch(() => {})
      unlock()
      settle()
    },
    quiet(slot) {
      if (known?.length === 1 && known[0] === String(slot)) cut()
    },
    rings(keys) {
      known = keys
      if (!keys) {
        // Mute even notes already scheduled in Web Audio. Keep the next beat
        // during a brief view change so a rapid return cannot double the bell.
        cut()
        sample = false
        return
      }
      for (const key of [...since.keys()]) if (!keys.includes(key)) since.delete(key)
      if (keys.length && !since.size) hush()
      for (const key of keys) if (!since.has(key)) since.set(key, now())
      if (!due()) hush()
      else if (!timer) beat()
    },
  }
}

type Link = Parameters<typeof bannerText>[0] & Pick<SessionState, 'viewId' | 'requestedViewId' | 'epoch' | 'grants' | 'cards'>
export interface ChimePage {
  view: { get(): ViewData }
  session: { state: Readable<Link> }
  storage: () => StorageLike | null
}

/** Identical slot keys across views keep one cadence and one ten-minute limit.
 * Only a wall receives the room projection. Never consult retained Home data. */
export function ringing(view: ViewData, link: Link): string[] | null {
  if (bannerText(link) || link.epoch === null || !view.viewId ||
    view.viewId !== link.viewId || view.viewId !== link.requestedViewId) return null
  if (view.viewId.startsWith('rooms/')) return view.ringingSlots?.map(String) ?? []
  if (view.viewId !== 'home' || !link.grants?.length) return null
  return timerBoard(view.byGroup.timers ?? [], 0).rows
    .filter(({ status, timer }) => status === 'ringing' && timer.state === 'idle')
    .map(({ slot }) => String(slot))
}

let page: Chime | null = null

/** The page's one chime. It follows the current snapshot, whatever sheet is open. */
export function pageChime({ view, session, storage }: ChimePage): Chime {
  if (page) return page
  const chime = createChime({
    audio: () => {
      try {
        return new window.AudioContext()
      } catch {
        return null
      }
    },
    storage: storage(),
    touches: window,
  })
  // The shell sets view synchronously before this subscriber runs. Reading
  // both here avoids briefly pairing a new model with the previous admission.
  session.state.subscribe(link => {
    // Only a snapshot in force names this display. Between two of them the last word stands.
    if (link.cards) chime.byDefault(link.cards.includes('chime'))
    chime.rings(ringing(view.get(), link))
  })
  return (page = chime)
}
