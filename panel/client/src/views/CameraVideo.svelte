<script lang="ts">
  import { untrack } from 'svelte'
  import { bannerText } from '../core/status.ts'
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
  const active = $derived(phase === 'starting' || phase === 'playing' || phase === 'stalled')
  let cancel: (() => void) | undefined
  let switching = false

  function start(retryBusy: boolean) {
    cancel = playCamera(video, cameraKey || wallKeys.split(','), epoch, next => {
      phase = next
      onphase(next)
    }, retryBusy)
  }

  // A queued recovery belongs to this target and grant. Stop and terminal
  // failures leave the player idle until another tap.
  $effect(() => {
    if (!current || !epoch || !(cameraKey || wallKeys)) return
    if (inline || wallEnabled) untrack(() => start(switching))
    return () => {
      switching = active
      cancel?.()
      cancel = undefined
      phase = 'idle'
    }
  })

  function toggle() {
    if (active) cancel?.()
    else if (current) start(false)
  }
</script>

<video bind:this={video} muted playsinline class:playing={phase === 'playing'}></video>
{#if cameraKey || phase !== 'playing'}
  <div>
    {#if cameraKey && phase === 'stalled'}
      <span role="status">Playback stalled. Retrying…</span>
    {:else if cameraKey && (phase === 'starting' || phase === 'failed')}
      <span role="status">{phase === 'starting' ? 'Connecting…' : 'Video unavailable'}</span>
    {/if}
    <button type="button" data-testid="camera-video-toggle" disabled={!current} onclick={toggle}>
      {active ? inline ? 'Pause video' : 'Stop' : phase === 'failed' ? 'Retry live' : 'Play live'}
    </button>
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
  button { min-width: 44px; min-height: 48px; padding-inline: 16px; }
</style>
