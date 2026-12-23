<script lang="ts">
  import { cameraLabels } from '../core/camera-labels.ts'
  import { cameraFeedKeys, watchCameras, type CameraSelection } from '../core/camera-view.ts'
  import type { Entry } from '../core/view-model.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, themeOpen } from '../shell/runtime.ts'
  import CameraVideo from './CameraVideo.svelte'
  import type { CameraPhase } from './camera-video.ts'

  let { entries, epoch, demand, inline = false }: { inline?: boolean; entries: readonly Entry[]; epoch: number | null; demand: string } = $props()
  const labels = $derived(cameraLabels(entries))
  let visible = $state.raw(!document.hidden)
  // Stable across unrelated diffs and label changes. Keep missing readings
  // in their slots, but never request a picture for one.
  let paused = $state(false)
  const keys = $derived(!paused && visible ? demand : '')
  let selection = $state.raw<CameraSelection | null>(null)
  const selected = $derived(selection?.key ?? '')
  const feedKeys = $derived(cameraFeedKeys(keys, selection))
  let frames = $state.raw<ReadonlyMap<string, string> | null>()
  let grant = $state.raw<{ epoch: number; keys: string; wall: boolean }>()
  const videoEnabled = $derived(!!grant && grant.epoch === epoch && grant.keys === feedKeys)
  const wallEnabled = $derived(videoEnabled && !!grant?.wall)
  const wallKeys = $derived(wallEnabled && feedKeys.split(',').length === 9 ? feedKeys : '')
  let phase = $state.raw<CameraPhase>('idle')
  let feed: ReturnType<typeof watchCameras>
  let idle: ReturnType<typeof setTimeout>

  function onphase(next: CameraPhase) {
    phase = next
    // visibilitychange can stop the player before the watcher is disposed.
    if (!document.hidden && videoEnabled) feed.setPlaying(next === 'playing')
  }

  function touch(event?: globalThis.Event) {
    clearTimeout(idle)
    // Pausing the garage feed must not dismiss a door confirmation.
    idle = inline ? setTimeout(() => paused = true, 120_000) : setTimeout(() => detail.set(null), 120_000)
    if (event?.isTrusted && !document.hidden && videoEnabled && phase === 'playing') feed.activity()
  }

  function onkeydown(event: globalThis.KeyboardEvent) {
    if ($themeOpen || event.defaultPrevented || event.repeat) return
    if (event.key === 'Escape' && selected) {
      // App handles the next Escape. Keep focus on this camera when the grid returns.
      event.preventDefault()
      document.querySelector<globalThis.HTMLButtonElement>('.camera-wall .back')?.focus({ preventScroll: true })
      selection = null
      touch()
    }
  }

  $effect(() => {
    touch()
    return () => clearTimeout(idle)
  })

  $effect(() => {
    if (!epoch || !feedKeys) return
    const requested = { epoch, keys: feedKeys }
    feed = watchCameras(
      epoch, feedKeys.split(','), () => selected, next => frames = next, (video, wall) => {
        grant = video ? { ...requested, wall } : undefined
      },
    )
    return () => {
      feed.stop()
      frames = undefined
      phase = 'idle'
      selection = null
    }
  })
</script>

<svelte:document {onkeydown} onvisibilitychange={() => visible = !document.hidden} />

<section class="camera-wall" class:inline data-selected={selected} data-testid="cameras" aria-label={inline ? 'Garage camera' : 'Cameras'} onpointerdown={touch} onfocusin={touch}>
  {#if paused}
    <button type="button" class="resume" onclick={() => { paused = false; touch() }}>Show camera</button>
  {/if}
  {#each entries.filter(e => !selected || e.key === selected) as entry (entry.key)}
    {@const url = frames?.get(entry.key)}
    {@const available = keys.split(',').includes(entry.key)}
    {@const label = labels.get(entry.key)}
    <article class="preview">
      {#if available && url}
        <img src={url} alt="" onerror={() => feed.failed(entry.key, url)} />
      {:else}
        <span class="notice">{url === '' || frames === null || !available ? 'Preview unavailable' : 'Loading…'}</span>
      {/if}
      <button type="button" class:back={!!selected} data-testid={selected ? 'camera-back' : 'camera-' + entry.key}
        aria-label={selected ? inline ? 'Back to preview' : 'Back to all cameras' : 'Enlarge ' + label}
        disabled={!selected && (!available || frames === null)}
        onclick={() => selection = selection ? null : { key: entry.key, gridKeys: keys }}>
        {#if selected}
          <Icon name="back" />Back
        {:else}
          <span class="name">{label}</span>
        {/if}
      </button>
      {#if selected}<span class="name">{label}</span>{/if}
    </article>
  {/each}
  {#if videoEnabled && frames && epoch && (selected || wallKeys)}
    <CameraVideo cameraKey={selected} {wallKeys} {wallEnabled} {epoch} {onphase} />
  {/if}
  {#if !selected && frames && phase !== 'playing'}
    <span class="wall-status" role="status">
      {phase === 'stalled' ? 'Playback stalled. Retrying…' : phase === 'starting' ? 'Starting live…' : 'Snapshots'}
    </span>
  {/if}
</section>

<style>
  .camera-wall {
    --camera-control: 400 clamp(14px, 1.5vh, 16px)/1.25 var(--font);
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
    height: clamp(160px, 31vh, 320px);
  }
  .camera-wall.inline:not([data-selected=""]) { height: min(52vh, 550px); }
  .inline .resume {
    position: absolute;
    z-index: 3;
    inset: 0;
    background: #000;
    color: #fff;
  }
  .preview {
    position: relative;
    overflow: hidden;
    display: grid;
    place-items: center;
  }
  .notice { color: #aaa; text-align: center; }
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
    max-width: calc(100% - 9em);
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
    font: var(--camera-control);
  }
  .back :global(svg) { width: 23px; height: 23px; }
</style>
