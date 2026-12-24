<script lang="ts">
  import { cameraOn } from '../core/camera-demand.ts'
  import { watchCameras } from '../core/camera-view.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { session, themeOpen } from '../shell/runtime.ts'
  import CameraVideo from './CameraVideo.svelte'
  import type { CameraPhase } from './camera-video.ts'

  interface Named { cameraName?: string }
  let { entries, epoch: current, demand, inline }: { inline?: boolean; entries: readonly Entry[]; epoch: number | null; demand: string } = $props()
  const live = session.state
  // A reading that changes leaves the session as it is. Without this, each one would restart the picture.
  const epoch = $derived(current)
  let visible = $state.raw(!document.hidden)
  // Stable across unrelated diffs, label changes and a camera that goes or returns.
  // The garage sheet has no grid. Only its one marked Home key can play.
  const keys = $derived((!inline || (entries.length === 1 && entries[0].garageCamera && entries[0].key === demand))
    && visible ? demand : '')
  let selection = $state.raw('')
  const selected = $derived(inline ? keys : selection)
  /** A camera that is off keeps its place, but nobody asks for its picture. */
  const wanted = (key: string) => (!selected || key === selected) && entries.some(e => e.key === key && cameraOn(e))
  // The garage picture grows out of its sheet and back with the same player, so it never restarts.
  let full = $state.raw(false)
  const large = $derived(inline ? full : !!selected)
  let frames = $state.raw<ReadonlyMap<string, string> | null>()
  let grant = $state.raw<{ epoch: number; keys: string; wall: boolean }>()
  const videoEnabled = $derived(!!grant && grant.epoch === epoch && grant.keys === keys)
  const wallEnabled = $derived(videoEnabled && !!grant?.wall)
  const wallKeys = $derived(!inline && wallEnabled && keys.split(',').length === 9 ? keys : '')
  let phase = $state.raw<CameraPhase>('idle')
  let feed: ReturnType<typeof watchCameras>

  function onphase(next: CameraPhase) {
    phase = next
    // visibilitychange can stop the player before the watcher is disposed.
    if (!document.hidden && videoEnabled) feed.setPlaying(next === 'playing')
  }

  function onkeydown(event: globalThis.KeyboardEvent) {
    if ($themeOpen || event.defaultPrevented || event.repeat) return
    if (event.key === 'Escape' && large) {
      // App handles the next Escape. Keep focus on this camera when the grid or the sheet returns.
      event.preventDefault()
      document.querySelector<globalThis.HTMLButtonElement>('.camera-wall .back')?.focus({ preventScroll: true })
      selection = ''
      full = false
    }
  }

  $effect(() => {
    if (!epoch || !keys) return
    const requested = { epoch, keys }
    feed = watchCameras(
      epoch, keys.split(','), wanted, next => frames = next, (video, wall) => {
        grant = video ? { ...requested, wall } : undefined
      },
    )
    return () => {
      feed.stop()
      frames = undefined
      phase = 'idle'
    }
  })
</script>

<svelte:document {onkeydown} onvisibilitychange={() => visible = !document.hidden} />

<section class="camera-wall" class:inline class:full data-selected={selected} data-testid="cameras" aria-label={inline ? 'Garage camera' : 'Cameras'}>
  {#each entries.filter(e => !selected || e.key === selected) as entry (entry.key)}
    {@const url = frames?.get(entry.key)}
    {@const off = !cameraOn(entry)}
    {@const available = keys && !off}
    <!-- The gateway names the wall as a whole, so a tile keeps its name when it is enlarged. -->
    {@const label = ($live.model?.[entry.key] as Named | undefined)?.cameraName ?? entry.label}
    <article class="preview">
      {#if available && url}
        <img src={url} alt="" onerror={() => feed.failed(entry.key, url)} />
      {:else}
        {@const wait = available && url !== '' && frames !== null}
        <span class="notice" class:off class:wait>{off ? 'Camera unavailable' : wait ? 'Loading…' : 'Preview unavailable'}</span>
      {/if}
      <button type="button" class:back={large} data-testid={large ? 'camera-back' : 'camera-' + entry.key}
        aria-label={large ? inline ? 'Back to Garage' : 'Back to all cameras' : 'Enlarge ' + label}
        disabled={!large && (!available || frames === null)}
        onclick={() => {
          if (inline) full = !full
          else selection = selection ? '' : entry.key
        }}>
        {#if large}
          <Icon name="back" />Back
        {:else if inline}
          <span class="grow">Enlarge</span>
        {:else}
          <span class="name">{label}</span>
        {/if}
      </button>
      {#if large}<span class="name">{label}</span>{/if}
    </article>
  {/each}
  {#if videoEnabled && frames && epoch && (selected ? wanted(selected) : wallKeys)}
    <CameraVideo cameraKey={selected} {wallKeys} {wallEnabled} {inline} {epoch} {onphase} />
  {/if}
  {#if inline}
    {#if !full && (phase === 'playing' || frames?.get(selected))}
      <span class="wall-status" role="status">{phase === 'playing' ? 'Live' : 'Snapshots'}</span>
    {/if}
  {:else if !selected && frames && phase !== 'playing'}
    <span class="wall-status" class:wait={phase === 'starting'} role="status">
      {phase === 'stalled' ? 'Playback stalled. Retrying…' : phase === 'starting' ? 'Starting live…' : 'Snapshots'}
    </span>
  {/if}
</section>

<style>
  .camera-wall {
    --camera-control: 400 clamp(14px, 1.5vh, 16px)/1.25 var(--font);
    /* Keeps a control visible over a black edge of the picture. */
    --camera-edge: inset 0 0 0 1px #fff4;
    position: relative;
    isolation: isolate;
    flex: 1;
    min-height: 0;
    display: grid;
    grid-template: repeat(3, minmax(0, 1fr)) / repeat(3, minmax(0, 1fr));
    background: #000;
    color: #fff;
    font: 400 clamp(12px, 1.4vh, 15px)/1.25 var(--font);
  }
  .camera-wall:not([data-selected=""]) { grid-template: 1fr / 1fr; }
  .camera-wall.inline {
    grid-template: 1fr / 1fr;
    height: 100%;
  }
  /* The enlarged garage covers the sheet and the page. What it hides cannot be reached. */
  .full { position: fixed; inset: 0; z-index: 8; }
  :global(.detail:has(.camera-wall.full)) { z-index: 8; }
  :global(.detail:has(.camera-wall.full) :is(.sheet-handle, .line, .access-sheets > :not(.garage-camera))) { visibility: hidden; }
  .grow {
    position: absolute;
    top: 8px;
    right: 8px;
    display: grid;
    align-items: center;
    min-height: 48px;
    padding-inline: 16px;
    background: #000a;
    border-radius: 4px;
    box-shadow: var(--camera-edge);
    font: var(--camera-control);
  }
  .preview {
    position: relative;
    overflow: hidden;
    display: grid;
    place-items: center;
  }
  .notice { color: #aaa; text-align: center; }
  /* Over the wall's one picture, which has only a symbol there. */
  .off { position: absolute; inset: 0; z-index: 2; display: grid; place-items: center; background: #000; }
  .wall-status {
    position: absolute;
    z-index: 3;
    top: 8px;
    left: 8px;
    padding: 4px 8px;
    background: #000a;
    border-radius: 2px;
    pointer-events: none;
  }
  /* On one line with Enlarge. */
  .inline .wall-status { top: 32px; transform: translateY(-50%); }
  img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
  }
  @media (min-aspect-ratio: 3/2) and (max-aspect-ratio: 2/1) {
    [data-selected=""] img { object-fit: cover; }
  }

  /* Keep the hit targets and seams aligned with exact thirds of the picture. */
  .preview > button {
    position: absolute;
    inset: 0;
    z-index: 2;
    min-height: 0;
    min-width: 0;
    color: #fff;
  }
  .preview:not(:nth-of-type(3n)) > button:not(.back) { border-right: 1px solid #000; }
  .preview:nth-of-type(-n+6) > button:not(.back) { border-bottom: 1px solid #000; }
  button:active:enabled { transform: none; outline: 2px solid #fffb; outline-offset: -2px; }
  .name {
    position: absolute;
    z-index: 2;
    left: 0.55em;
    bottom: 0.5em;
    padding: 0.17em 0.4em;
    max-width: calc(100% - 1.1em);
    white-space: nowrap;
    text-overflow: ellipsis;
    overflow: hidden;
    background: #000a;
    border-radius: 2px;
    pointer-events: none;
  }
  .preview > .name {
    font: var(--camera-control);
    max-width: calc(100% - 20em);
  }
  .preview > button.back {
    inset: 8px auto auto 8px;
    z-index: 3;
    display: flex;
    align-items: center;
    padding: 0 14px 0 6px;
    min-height: 48px;
    background: #000a;
    border-radius: 4px;
    box-shadow: var(--camera-edge);
    font: var(--camera-control);
  }
  .back :global(svg) { width: 23px; height: 23px; }
</style>
