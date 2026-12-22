<script lang="ts">
  import { nowPlaying } from '../core/now-playing.ts'
  import type { Entry } from '../core/view-model.ts'
  import DeviceActions from './DeviceActions.svelte'
  import VolumeSlider from './VolumeSlider.svelte'

  // One media player's board under the detail header.
  let { entry }: { entry: Entry } = $props()

  const playing = $derived(nowPlaying(entry))
</script>

<article class="card board" data-testid="detail-{entry.key}" data-tone={playing.tone}>
  <h2 class="ell">{entry.label}</h2>
  <div class="now" data-testid="now-playing" data-state={playing.status}>
    <p class="state ell">{playing.state}</p>
    {#if playing.title}
      <p class="track clamp2">{playing.title}</p>
    {/if}
    {#if playing.artist}
      <p class="artist ell">{playing.artist}</p>
    {/if}
  </div>
  {#if playing.volume}
    <p class="volume"><span class="muted">Volume</span> {playing.volume}</p>
  {/if}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1'}<VolumeSlider {entry} /><DeviceActions {entry} />{/if}
</article>

<style>
  /* One board over the rest of the detail. Nothing scrolls: text that does not fit is cut. Colors come from the role tokens. */
  .board {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 16px;
    padding: 32px 40px;
    overflow: hidden;
  }

  h2 {
    flex: none;
    color: var(--muted);
    font: var(--value);
    letter-spacing: -1px;
  }

  .now {
    display: flex;
    flex: 1;
    flex-direction: column;
    justify-content: center;
    gap: 16px;
    min-height: 0;
    overflow: hidden;
    overflow-wrap: anywhere;
  }

  .state {
    flex: none;
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  /* With no track to show, the state is the board. */
  .state:last-child {
    font: var(--display);
    letter-spacing: -3px;
  }

  .track {
    flex: none;
    font: var(--display);
    letter-spacing: -3px;
  }

  .artist {
    flex: none;
    color: var(--muted);
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  .volume {
    flex: none;
    padding-top: 16px;
    border-top: 1px solid var(--line);
    font: var(--value);
    letter-spacing: -1px;
  }

  [data-state='playing'] > .state {
    color: var(--primary);
  }

  [data-state='idle'] > .state {
    color: var(--muted);
  }

  [data-state='unavailable'] > .state,
  [data-state='unknown'] > .state {
    color: var(--muted);
    font-style: italic;
  }
</style>
