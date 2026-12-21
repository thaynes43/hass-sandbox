<script lang="ts">
  import { bannerText } from '../core/status.ts'
  import { session } from '../shell/runtime.ts'
  import { playCamera } from './camera-video.ts'

  let { cameraKey, epoch }: { cameraKey: string; epoch: number } = $props()
  const live = session.state
  const current = $derived($live.viewId === 'home' && $live.epoch === epoch && !bannerText($live))
  let video: HTMLVideoElement
  let state = $state('idle')
  const active = $derived(state === 'starting' || state === 'playing')
  let cancel: (() => void) | undefined

  // Invalidate the old tap even if the parent reuses this component.
  $effect.pre(() => {
    if (current && cameraKey && epoch) return () => cancel?.()
  })

  function toggle() {
    if (active) cancel?.()
    else if (current) cancel = playCamera(video, cameraKey, epoch, (next) => { state = next })
  }
</script>

<video bind:this={video} muted playsinline class:playing={state === 'playing'}></video>
<div>
  {#if state === 'failed'}<span role="status">Video unavailable</span>{/if}
  <button type="button" class="chip" data-testid="camera-video-toggle" disabled={!current} onclick={toggle}>
    {active ? 'Stop' : state === 'failed' ? 'Retry live' : 'Play live'}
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
