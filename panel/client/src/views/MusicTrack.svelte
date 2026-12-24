<script lang="ts">
  import type { Player, Sheet } from '../core/music-sheet.ts'
  import { span, type Entry } from '../core/view-model.ts'
  import Slider from './Slider.svelte'

  // How far the track is. It runs on by itself, once a second and only while this is on screen. A display that may
  // move it gives the speaker's own controls, and has the place from them: that needs no agreement about the time of day.
  let { entry, player, view, seek }: {
    entry: Entry
    player?: Player
    view?: Sheet
    seek?(player: Player, seconds?: number): void
  } = $props()

  // By the view: a player stays the same one from reading to reading, while its track moves on.
  const own = $derived(view && player?.track)
  const track = $derived(own ?? entry.track)
  let at = $state.raw(0)
  $effect(() => {
    if (!track) return
    const { from, at: place, of } = track
    const began = from ? from * 1000 : Date.now() - place! * 1000
    const tick = () => { at = Math.max(0, Math.min(of, (Date.now() - began) / 1000)) }
    tick()
    if (entry.state !== 'playing') return
    const timer = window.setInterval(tick, 1000)
    return () => window.clearInterval(timer)
  })

  // Another song does not take the line from under the finger. It is sent for the song that it was begun in, or not at all.
  let held: { player: Player; of: number; at: number } | undefined = $state.raw()
  let from: Player | undefined
  function draft(seconds: number | null, lost?: unknown) {
    if (seconds !== null) held = { player: player!, of: track!.of, ...held, at: seconds }
    else {
      from = held?.player
      held = undefined
      if (lost) seek!(player!)
    }
  }
  const shown = $derived(held?.at ?? (view?.pending === 'seek' ? view.wanted! : at))
  const time = (seconds: number) => span(Math.floor(seconds) * 1000)
</script>

{#if track}
  <div class="track">
    <span>{time(shown)}</span>
    <Slider level={held || own?.set ? { enabled: true, pending: view!.sending, note: '', value: 0, invoke: seconds => seek!(from!, seconds) } : undefined}
      of={entry.key} {shown} min={0} max={held?.of ?? track.of} ondraft={draft}
      testid="music-track" name="Place in the track, {entry.label}" text="{time(shown)} of {time(track.of)}" />
    <span>{time(held?.of ?? track.of)}</span>
  </div>
{/if}

<style>
  .track { display: flex; align-items: center; gap: 12px; font: 500 17px/22px var(--font); font-variant-numeric: tabular-nums; }
  .track :global(.slide) { height: 48px; }
</style>
