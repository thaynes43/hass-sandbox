<script lang="ts">
  import { bannerText } from '../core/status.ts'
  import { session } from '../shell/runtime.ts'
  import { playCamera } from './camera-video.ts'

  let { cameraKey, epoch }: { cameraKey: string; epoch: number } = $props()
  const live = session.state
  const current = $derived($live.viewId === 'home' && $live.epoch === epoch && !bannerText($live))
  let video: globalThis.HTMLVideoElement
  let phase = $state('idle')
  const active = $derived(phase === 'starting' || phase === 'playing')
  let cancel: (() => void) | undefined

  // Invalidate the old tap even if the parent reuses this component.
  $effect.pre(() => {
    if (current && cameraKey && epoch) return () => {
      cancel?.()
      cancel = undefined
      phase = 'idle'
    }
  })

  function toggle() {
    if (active) cancel?.()
    else if (current) cancel = playCamera(video, cameraKey, epoch, (next) => { phase = next })
  }
</script>

<video bind:this={video} muted playsinline class:playing={phase === 'playing'}></video>
<div>
  {#if phase === 'starting' || phase === 'failed'}
    <span role="status">{phase === 'starting' ? 'Connecting…' : 'Video unavailable'}</span>
  {/if}
  <button type="button" class="chip primary" data-testid="camera-video-toggle" disabled={!current} onclick={toggle}>
    {active ? 'Stop' : phase === 'failed' ? 'Retry live' : 'Play live'}
  </button>
</div>

<style>
  video {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    background: var(--canvas);
    visibility: hidden;
    pointer-events: none;
  }
  video.playing { visibility: visible; }
  div {
    position: absolute;
    bottom: 12px;
    right: 12px;
    display: flex;
    align-items: center;
    background: var(--surface);
    color: var(--ink);
    border-radius: var(--pill);
  }
  span { padding: 0 16px; font: var(--detail); }
  button { min-width: 44px; min-height: 48px; }
</style>
