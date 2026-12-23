import type { Player } from './music-sheet.ts'

type Volume = { value: number; enabled: boolean; pending: boolean; invoke(percent: number): void } | undefined
type Track = EventTarget & {
  getBoundingClientRect(): { left: number; width: number }
  setPointerCapture(pointer: number): void
}

/**
 * One volume gesture, from press to release. It previews locally and submits at
 * most once, on release. A level is absolute, so a new track does not end the
 * gesture. Another speaker, a lost grant, a pending command or a lost pointer does.
 */
export function volumeDrag(show: (percent: number | null) => void) {
  let held: { player: string; home: string; track: Track | null; source: number; value: number; pointer: number | null; invoke(percent: number): void } | null = null

  function preview(value: number) {
    if (!held || !Number.isFinite(value)) return
    held.value = Math.max(0, Math.min(100, Math.round(value)))
    show(held.value)
  }
  function begin(player: Player, volume: Volume, pointer: number | null, track: Track | null = null) {
    if (held || !volume?.enabled || volume.pending) return false
    held = { player: player.id, home: player.home, track, source: volume.value, value: volume.value, pointer, invoke: volume.invoke }
    return true
  }
  function cancel() {
    if (!held) return
    held = null
    show(null)
  }
  function commit() {
    const edit = held
    cancel()
    if (edit && edit.value !== edit.source) edit.invoke(edit.value)
  }
  function at(event: PointerEvent) {
    const { left, width } = held!.track!.getBoundingClientRect()
    if (!Number.isFinite(width) || width <= 0 || !Number.isFinite(event.clientX - left)) return cancel()
    preview(100 * (event.clientX - left) / width)
  }

  return {
    cancel,
    /** Run for every update: only the speaker and grant the gesture began with may finish it. */
    sync(player: Player | undefined, volume: Volume) {
      // The card knows the speaker before the gateway names it. That is not another speaker.
      if (held && (held.home !== player?.home || (held.player && held.player !== player.id) || !volume?.enabled || volume.pending)) cancel()
    },
    /** `captured` is the slider of a press that waited for this code, and that holds its pointer already. */
    down(event: PointerEvent, player: Player, volume: Volume, captured?: Track) {
      const track = captured ?? event.currentTarget as Track
      if (!event.isTrusted || event.button !== 0 || !event.isPrimary || !begin(player, volume, event.pointerId, track)) return
      try {
        if (!captured) track.setPointerCapture(event.pointerId)
      } catch {
        return cancel()
      }
      at(event)
    },
    move(event: PointerEvent) {
      if (event.isTrusted && held && held.pointer === event.pointerId) at(event)
    },
    up(event: PointerEvent) {
      if (!event.isTrusted || !held || held.pointer !== event.pointerId) return
      at(event)
      commit()
    },
    keydown(event: KeyboardEvent, player: Player, volume: Volume) {
      if (!event.isTrusted) return
      if (event.key === 'Escape') {
        // The first Escape ends the gesture. The sheet stays open.
        if (held) event.preventDefault()
        return cancel()
      }
      const from = held?.value ?? volume?.value ?? 0
      const next = target(event.key, from)
      if (next === undefined) return
      event.preventDefault()
      if (held ? held.pointer === null : !event.repeat && begin(player, volume, null)) preview(next)
    },
    keyup(event: KeyboardEvent) {
      if (event.isTrusted && held?.pointer === null && target(event.key, 0) !== undefined) commit()
    },
  }
}

function target(key: string, from: number): number | undefined {
  switch (key) {
    case 'ArrowUp': case 'ArrowRight': return from + 1
    case 'ArrowDown': case 'ArrowLeft': return from - 1
    case 'PageUp': return from + 10
    case 'PageDown': return from - 10
    case 'Home': return 0
    case 'End': return 100
  }
}
