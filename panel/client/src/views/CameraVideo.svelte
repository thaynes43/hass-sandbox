<script lang="ts">
  import { untrack } from 'svelte'
  import { bannerText } from '../core/status.ts'
  import Icon from '../shell/Icon.svelte'
  import { session } from '../shell/runtime.ts'
  import { playCamera, type CameraPhase } from './camera-video.ts'

  let { cameraKey, wallKeys, wallEnabled, inline, epoch, onphase }: {
    cameraKey: string
    wallKeys: string
    wallEnabled: boolean
    inline: boolean | undefined
    epoch: number
    onphase: (phase: CameraPhase) => void
  } = $props()
  const live = session.state
  const current = $derived($live.viewId === 'home' && $live.epoch === epoch && !bannerText($live))
  let video: globalThis.HTMLVideoElement
  let phase = $state.raw<CameraPhase>('idle')
  // What this feed carries, and whether it is heard. Every camera opens muted.
  let sound = $state.raw(false)
  let muted = $state.raw(true)
  const active = $derived(phase === 'starting' || phase === 'playing' || phase === 'stalled')
  let cancel: (() => void) | undefined

  function start() {
    cancel?.()
    cancel = playCamera(video, cameraKey || wallKeys.split(','), epoch, (next, audible) => {
      phase = next
      sound = !!audible
      onphase(next)
    })
  }

  // The player and its next attempts belong to this target and grant. A stopped
  // one stays idle until another tap.
  $effect(() => {
    if (!current || !epoch || !(cameraKey || wallKeys)) return
    if (inline || wallEnabled) untrack(start)
    return () => {
      cancel?.()
      cancel = undefined
      phase = 'idle'
    }
  })

  function toggle() {
    if (active) cancel?.()
    else if (current) start()
  }
</script>

<video bind:this={video} muted playsinline class:playing={phase === 'playing'} onvolumechange={() => muted = video.muted}></video>
{#if cameraKey || phase !== 'playing'}
  <div>
    {#if cameraKey && phase === 'stalled'}
      <span role="status">Playback stalled. Retrying…</span>
    {:else if cameraKey && (phase === 'starting' || phase === 'failed')}
      <span class:wait={phase === 'starting'} role="status">{phase === 'starting' ? 'Connecting…' : 'Video unavailable'}</span>
    {/if}
    <p>
      {#if cameraKey && sound}
        <button type="button" data-testid="camera-sound" onclick={() => video.muted = !muted}>
          <Icon name={muted ? 'muted' : 'volume'} />{muted ? 'Unmute' : 'Mute'}
        </button>
      {/if}
      <button type="button" data-testid="camera-video-toggle" disabled={!current} onclick={toggle}>
        {active ? inline ? 'Pause video' : 'Stop' : phase === 'failed' ? 'Retry live' : 'Play live'}
      </button>
    </p>
  </div>
{/if}

<style>
  video {
    position: absolute;
    z-index: 1;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    background: #000;
    visibility: hidden;
    pointer-events: none;
  }
  :global(.camera-wall[data-selected=""]) > video { object-fit: fill; }
  video.playing { visibility: visible; }
  div {
    position: absolute;
    z-index: 3;
    bottom: 8px;
    right: 8px;
    display: flex;
    flex-direction: column;
    align-items: end;
    gap: 4px;
    font: var(--camera-control);
  }
  span, button { background: #000a; border-radius: 4px; color: #fff; }
  span { padding: 4px 8px; }
  p { display: flex; gap: 8px; }
  button { display: flex; align-items: center; gap: 8px; min-width: 48px; min-height: 48px; padding-inline: 16px; box-shadow: var(--camera-edge); }
  button :global(svg) { width: 23px; height: 23px; }
</style>
